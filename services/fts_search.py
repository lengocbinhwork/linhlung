"""Tìm kiếm toàn văn tiếng Việt (có dấu & không dấu) bằng SQLite FTS5.

Chỉ phụ thuộc tầng đáy shared/ và services.db_core (0 phụ thuộc ngược).
Hỗ trợ 9 nguồn dữ liệu:
  - knowledge (data/learned_knowledge_snapshot.json + cập nhật trực tiếp từ SQLite)
  - ky_ngo, nhan_gian, thanh_tuu, tham_hiem, cot_truyen, dau_chan, phong_vat,
    nghe_nghiep (mỗi nguồn là một thư mục ``data/<key>/*.json``)
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import unicodedata
from pathlib import Path
from typing import Any

from shared.config import BASE_DIR, KNOWLEDGE_SNAPSHOT_FILE, LOOKUP_DATA_DIRS
from shared.logger_setup import get_logger
from services.db_core import _DB_LOCK, _connect

_log = get_logger("fts_search")

_FTS_TABLE = "knowledge_fts"
# title/content giữ nguyên để hiển thị, nhưng chỉ index category + 2 cột ASCII:
# truy vấn luôn được bỏ dấu trước khi MATCH nên index thêm bản có dấu chỉ tốn dung lượng.
_KNOWLEDGE_FTS_COLUMNS = """
                source_type UNINDEXED,
                source_key UNINDEXED,
                category,
                title UNINDEXED,
                content UNINDEXED,
                title_ascii,
                content_ascii"""
_ASCII_ONLY_INDEX = re.compile(r"\btitle\s+UNINDEXED\b", re.IGNORECASE)
_ASCII_ONLY_INDEX_CONTENT = re.compile(r"\bcontent\s+UNINDEXED\b", re.IGNORECASE)
# Ghi chú yêu cầu kiểu "Jessie muốn lưu danh sách các kỳ ngộ..." — không phải fact game.
_JUNK_KNOWLEDGE_RE = re.compile(r"muốn\s+lưu\s+(?:danh\s+sách\s+)?(?:các\s+)?kỳ\s+ngộ", re.IGNORECASE | re.UNICODE)
#: 8 nguồn JSON thư mục (giữ thứ tự khai báo trong LOOKUP_DATA_DIRS).
_LOOKUP_SOURCES: tuple[str, ...] = tuple(LOOKUP_DATA_DIRS.keys())
_LOOKUP_SOURCE_DIRS: dict[str, str] = dict(LOOKUP_DATA_DIRS)
_KY_NGO_DIR = _LOOKUP_SOURCE_DIRS["ky_ngo"]
_NHAN_GIAN_DIR = _LOOKUP_SOURCE_DIRS["nhan_gian"]


def _knowledge_fts_ddl(table: str = _FTS_TABLE) -> str:
    return (
        f"CREATE VIRTUAL TABLE IF NOT EXISTS {table} USING fts5("
        f"{_KNOWLEDGE_FTS_COLUMNS}, tokenize='unicode61 remove_diacritics 2'"
        ");"
    )


def _strip_vn_accents(text: str) -> str:
    """Chuẩn hóa tiếng Việt không dấu (đ/Đ -> d/D) để tìm kiếm chính xác."""
    s = str(text or "").replace("đ", "d").replace("Đ", "D")
    nfd = unicodedata.normalize("NFD", s)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn").lower()


def is_fts5_available(conn: sqlite3.Connection | None = None) -> bool:
    """Kiểm tra bảng FTS5 knowledge_fts đã tồn tại và SQLite hỗ trợ FTS5 hay chưa."""
    def _check(c: sqlite3.Connection) -> bool:
        row = c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (_FTS_TABLE,),
        ).fetchone()
        return row is not None

    try:
        if conn is not None:
            return _check(conn)
        with _DB_LOCK:
            with _connect() as c:
                return _check(c)
    except sqlite3.Error:
        return False


def _has_ascii_only_index(conn: sqlite3.Connection) -> bool:
    """Bảng đã dùng shape mới (title/content UNINDEXED) hay chưa."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (_FTS_TABLE,),
    ).fetchone()
    if row is None:
        return False
    ddl = str(row[0] or "")
    return bool(_ASCII_ONLY_INDEX.search(ddl) and _ASCII_ONLY_INDEX_CONTENT.search(ddl))


def _upgrade_fts5_ascii_only_index(conn: sqlite3.Connection) -> bool:
    """Chuyển knowledge_fts cũ (index cả title/content có dấu) sang shape UNINDEXED.

    Giữ nguyên 100% bản ghi đang có (kể cả mục chỉ tồn tại trong DB, không có trong
    JSON): đọc hết -> dựng bảng tạm -> DROP -> RENAME trong 1 savepoint, lỗi thì rollback.
    """
    if not is_fts5_available(conn) or _has_ascii_only_index(conn):
        return False
    tmp_table = f"{_FTS_TABLE}_shape_new"
    try:
        rows = [
            tuple(r)
            for r in conn.execute(
                f"SELECT source_type, source_key, category, title, content, title_ascii, content_ascii "
                f"FROM {_FTS_TABLE}"
            ).fetchall()
        ]
    except sqlite3.Error as e:
        _log.debug("[FTS5] Không đọc được bảng cũ để nâng shape: %s", e)
        return False
    conn.execute("SAVEPOINT fts5_shape_upgrade")
    try:
        conn.execute(f"DROP TABLE IF EXISTS {tmp_table};")
        conn.execute(_knowledge_fts_ddl(tmp_table))
        if rows:
            conn.executemany(
                f"INSERT INTO {tmp_table} "
                "(source_type, source_key, category, title, content, title_ascii, content_ascii) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        conn.execute(f"DROP TABLE {_FTS_TABLE};")
        conn.execute(f"ALTER TABLE {tmp_table} RENAME TO {_FTS_TABLE};")
        conn.execute("RELEASE fts5_shape_upgrade")
    except sqlite3.Error:
        _log.warning("[FTS5] Nâng shape knowledge_fts thất bại, giữ nguyên bảng cũ", exc_info=True)
        with contextlib.suppress(sqlite3.Error):
            conn.execute("ROLLBACK TO fts5_shape_upgrade")
            conn.execute("RELEASE fts5_shape_upgrade")
        with contextlib.suppress(sqlite3.Error):
            conn.execute(f"DROP TABLE IF EXISTS {tmp_table};")
        return False
    _log.info("[FTS5] Đã chuyển title/content sang UNINDEXED, giữ nguyên %d bản ghi", len(rows))
    return True


def ensure_fts5_table(conn: sqlite3.Connection) -> bool:
    """Tạo bảng ảo FTS5 idempotent (fallback êm nếu SQLite build thiếu FTS5)."""
    try:
        conn.execute(_knowledge_fts_ddl())
        _upgrade_fts5_ascii_only_index(conn)
        return True
    except sqlite3.OperationalError as e:
        _log.warning("[FTS5] SQLite không hỗ trợ FTS5 (hoặc lỗi tạo bảng): %s", e)
        return False


def build_fts_match_query(query: str, operator: str = "AND") -> str:
    """Chuyển chuỗi người dùng thành truy vấn FTS5 an toàn (chống lỗi cú pháp)."""
    norm = _strip_vn_accents(query)
    tokens = [tok for tok in re.findall(r"[a-z0-9]+", norm) if len(tok) >= 1]
    if not tokens:
        return ""
    op = " OR " if str(operator).upper() == "OR" else " AND "
    return op.join(f'"{tok}"*' for tok in tokens[:12])


def knowledge_source_key(category: str, subject: str, fact: str) -> str:
    """Khóa ổn định cho một mục ``knowledge`` trong FTS5.

    ``subject`` thường rỗng (giá trị mặc định của bảng) nên nếu chỉ dùng
    ``category:subject`` thì mọi fact không có chủ đề sẽ ghi đè lên nhau trong FTS
    (chỉ 1 dòng sống sót cho mỗi category). Băm phần ``fact`` làm khóa dự phòng để
    mỗi fact giữ đúng một dòng chỉ mục và có thể xoá/cập nhật chính xác.
    """
    cat = str(category or "chung").strip().lower()
    sub = str(subject or "").strip().lower()
    if sub:
        return f"{cat}:{sub}"
    digest = hashlib.sha1(str(fact or "").strip().encode("utf-8")).hexdigest()[:16]
    return f"{cat}:#{digest}"


def _is_junk_knowledge(subject: str, fact: str) -> bool:
    """Ghi chú dạng yêu cầu/lệnh ("muốn lưu danh sách...") không phải fact game -> bỏ khỏi FTS."""
    text = f"{subject or ''} {fact or ''}"
    return bool(_JUNK_KNOWLEDGE_RE.search(text))

def sync_all_knowledge_fts(conn: sqlite3.Connection | None = None) -> int:
    """Dựng lại toàn bộ chỉ mục FTS5 cho bảng ``knowledge`` (tối đa MAX_KNOWLEDGE_ITEMS dòng).

    Dùng sau mọi thao tác xoá/cập nhật/tỉa bớt tri thức để FTS không còn dòng "ma"
    (đã xoá) hoặc nội dung cũ (đã sửa). Chạy trong cùng transaction với caller.
    Lọc trùng theo ``source_key`` (nhiều fact cùng category+subject chỉ giữ bản đầu)
    và bỏ ghi chú rác không phải fact game.
    """
    def _apply(c: sqlite3.Connection) -> int:
        if not is_fts5_available(c):
            return 0
        c.execute(f"DELETE FROM {_FTS_TABLE} WHERE source_type = 'knowledge'")
        rows = c.execute("SELECT category, subject, fact FROM knowledge").fetchall()
        payload = []
        seen_keys: set[str] = set()
        for r in rows:
            cat = str(r[0] or "chung").strip() or "chung"
            sub = str(r[1] or "").strip()
            fact = str(r[2] or "").strip()
            if not sub and not fact:
                continue
            if _is_junk_knowledge(sub, fact):
                continue
            source_key = knowledge_source_key(cat, sub, fact)
            # Khóa chuẩn hóa (category:subject, hoặc category:#hash khi subject rỗng).
            norm_key = source_key.strip().lower()
            if norm_key in seen_keys:
                continue
            seen_keys.add(norm_key)
            payload.append((
                "knowledge",
                source_key,
                cat,
                sub,
                fact,
                _strip_vn_accents(sub),
                _strip_vn_accents(fact),
            ))
        if payload:
            c.executemany(
                f"INSERT INTO {_FTS_TABLE} "
                "(source_type, source_key, category, title, content, title_ascii, content_ascii) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                payload,
            )
        return len(payload)

    try:
        if conn is not None:
            return _apply(conn)
        with _DB_LOCK:
            with _connect() as c:
                return _apply(c)
    except sqlite3.Error as e:
        _log.debug("[FTS5] Lỗi dựng lại chỉ mục knowledge: %s", e)
        return 0


def sync_knowledge_fts_item(
    source_type: str,
    source_key: str,
    category: str,
    title: str,
    content: str,
    conn: sqlite3.Connection | None = None,
) -> bool:
    """Đồng bộ 1 mục vào knowledge_fts (idempotent: xóa khóa cũ rồi chèn mới)."""
    st = str(source_type or "knowledge").strip()
    sk = str(source_key or "").strip()
    if not sk:
        return False
    cat = str(category or "").strip()
    t = str(title or "").strip()
    b = str(content or "").strip()
    t_ascii = _strip_vn_accents(t)
    b_ascii = _strip_vn_accents(b)

    def _apply(c: sqlite3.Connection) -> bool:
        if not is_fts5_available(c):
            return False
        c.execute(
            f"DELETE FROM {_FTS_TABLE} WHERE source_type = ? AND source_key = ?",
            (st, sk),
        )
        c.execute(
            f"""
            INSERT INTO {_FTS_TABLE}
                (source_type, source_key, category, title, content, title_ascii, content_ascii)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (st, sk, cat, t, b, t_ascii, b_ascii),
        )
        return True

    try:
        if conn is not None:
            return _apply(conn)
        with _DB_LOCK:
            with _connect() as c:
                return _apply(c)
    except sqlite3.Error as e:
        _log.debug("[FTS5] Lỗi đồng bộ mục %s/%s: %s", st, sk, e)
        return False


def _load_quest_entries(folder: str, source_type: str) -> list[tuple[str, str, str, str, str, str, str]]:
    rows: list[tuple[str, str, str, str, str, str, str]] = []
    p = Path(folder)
    if not p.is_dir():
        return rows
    for fp in sorted(p.glob("*.json")):
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            _log.warning("[FTS5] Bỏ qua file lỗi %s: %s", fp.name, e)
            continue
        if not isinstance(data, dict):
            continue
        map_name = str(data.get("map") or fp.stem).strip()
        aliases = " ".join(str(a) for a in (data.get("aliases") or []) if a)
        for idx, q in enumerate(data.get("quests") or []):
            if not isinstance(q, dict):
                continue
            q_name = str(q.get("name") or "").strip()
            if not q_name:
                continue
            tier = str(q.get("tier") or "").strip()
            area = str(q.get("area") or "").strip()
            coords = str(q.get("coords") or "").strip()
            cond = str(q.get("condition") or "").strip()
            reward = str(q.get("reward") or "").strip()
            parts = [f"Bản đồ: {map_name}"]
            if tier:
                parts.append(f"Cấp: {tier}")
            if area:
                parts.append(f"Khu vực: {area}")
            if coords:
                parts.append(f"Tọa độ: {coords}")
            if cond:
                parts.append(f"Điều kiện: {cond}")
            if reward:
                parts.append(f"Thưởng: {reward}")
            if aliases:
                parts.append(f"Bí danh: {aliases}")
            title = f"{q_name} ({map_name})"
            body = " | ".join(parts)
            source_key = f"{fp.stem}:{idx}:{q_name}"
            rows.append((
                source_type,
                source_key,
                map_name,
                title,
                body,
                _strip_vn_accents(title),
                _strip_vn_accents(body),
            ))
    return rows


def _load_snapshot_entries(snapshot_path: str) -> list[tuple[str, str, str, str, str, str, str]]:
    rows: list[tuple[str, str, str, str, str, str, str]] = []
    fp = Path(snapshot_path)
    if not fp.is_file():
        return rows
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        _log.warning("[FTS5] Lỗi đọc snapshot %s: %s", fp, e)
        return rows
    items = data if isinstance(data, list) else (data.get("items") or data.get("knowledge") or [])
    seen_keys: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        cat = str(item.get("category") or "general").strip()
        sub = str(item.get("subject") or "").strip()
        fact = str(item.get("fact") or "").strip()
        if not sub and not fact:
            continue
        if _is_junk_knowledge(sub, fact):
            continue
        source_key = knowledge_source_key(cat, sub, fact)
        # Snapshot tích lũy có dòng lặp y hệt -> chỉ giữ bản ghi đầu tiên cho mỗi source_key.
        if source_key.strip().lower() in seen_keys:
            continue
        seen_keys.add(source_key.strip().lower())
        rows.append((
            "knowledge",
            source_key,
            cat,
            sub,
            fact,
            _strip_vn_accents(sub),
            _strip_vn_accents(fact),
        ))
    return rows


def index_json_knowledge_sources(
    *,
    ky_ngo_dir: str | None = None,
    nhan_gian_dir: str | None = None,
    thanh_tuu_dir: str | None = None,
    tham_hiem_dir: str | None = None,
    cot_truyen_dir: str | None = None,
    dau_chan_dir: str | None = None,
    phong_vat_dir: str | None = None,
    nghe_nghiep_dir: str | None = None,
    snapshot_path: str | None = None,
) -> dict[str, int]:
    """Lập chỉ mục lại toàn bộ nguồn JSON (8 thư mục + knowledge) vào FTS5.

    Các tham số ``*_dir`` giữ để tương thích ngược và cho phép test truyền thư mục
    tạm; bỏ trống thì dùng ``LOOKUP_DATA_DIRS`` trong ``shared/config.py``.
    """
    dirs = dict(_LOOKUP_SOURCE_DIRS)
    overrides = {
        "ky_ngo": ky_ngo_dir,
        "nhan_gian": nhan_gian_dir,
        "thanh_tuu": thanh_tuu_dir,
        "tham_hiem": tham_hiem_dir,
        "cot_truyen": cot_truyen_dir,
        "dau_chan": dau_chan_dir,
        "phong_vat": phong_vat_dir,
        "nghe_nghiep": nghe_nghiep_dir,
    }
    for src, override in overrides.items():
        if override is not None:
            dirs[src] = override
    snap = KNOWLEDGE_SNAPSHOT_FILE if snapshot_path is None else snapshot_path

    snap_rows = _load_snapshot_entries(snap)
    counts: dict[str, int] = {}
    all_rows = list(snap_rows)
    for src in _LOOKUP_SOURCES:
        rows = _load_quest_entries(dirs[src], src)
        all_rows.extend(rows)
    # Lọc trùng theo (source_type, source_key chuẩn hóa) trước khi ghi FTS: dữ liệu
    # knowledge/snapshot có thể có nhiều dòng cùng khóa (vd: 2 fact cùng category+subject).
    deduped_rows: list[tuple[str, str, str, str, str, str, str]] = []
    seen_row_keys: set[tuple[str, str]] = set()
    for row in all_rows:
        rk = (str(row[0]), str(row[1]).strip().lower())
        if rk in seen_row_keys:
            continue
        seen_row_keys.add(rk)
        deduped_rows.append(row)
    all_rows = deduped_rows
    for row in all_rows:
        counts[row[0]] = counts.get(row[0], 0) + 1
    counts.setdefault("knowledge", 0)
    for src in _LOOKUP_SOURCES:
        counts.setdefault(src, 0)

    with _DB_LOCK:
        with _connect() as conn:
            if not ensure_fts5_table(conn):
                return {"knowledge": 0, **{src: 0 for src in _LOOKUP_SOURCES}, "total": 0}
            sources = ("knowledge", *_LOOKUP_SOURCES)
            placeholders = ",".join("?" for _ in sources)
            conn.execute(
                f"DELETE FROM {_FTS_TABLE} WHERE source_type IN ({placeholders})",
                sources,
            )
            if all_rows:
                conn.executemany(
                    f"""
                    INSERT INTO {_FTS_TABLE}
                        (source_type, source_key, category, title, content, title_ascii, content_ascii)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    all_rows,
                )
    counts["total"] = len(all_rows)
    return counts


def search_fts(
    query: str,
    source_types: tuple[str, ...] | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Tìm kiếm toàn văn tiếng Việt có dấu/không dấu qua SQLite FTS5 (BM25)."""
    lim = max(1, min(int(limit), 200))
    match_and = build_fts_match_query(query, operator="AND")
    if not match_and:
        return []
    match_or = build_fts_match_query(query, operator="OR")

    def _run(conn: sqlite3.Connection, match_expr: str) -> list[dict[str, Any]]:
        if source_types:
            placeholders = ",".join("?" for _ in source_types)
            sql = f"""
                SELECT source_type, source_key, category, title, content, bm25({_FTS_TABLE}) AS rank
                FROM {_FTS_TABLE}
                WHERE {_FTS_TABLE} MATCH ? AND source_type IN ({placeholders})
                ORDER BY rank
                LIMIT ?
            """
            params = (match_expr, *source_types, lim)
        else:
            sql = f"""
                SELECT source_type, source_key, category, title, content, bm25({_FTS_TABLE}) AS rank
                FROM {_FTS_TABLE}
                WHERE {_FTS_TABLE} MATCH ?
                ORDER BY rank
                LIMIT ?
            """
            params = (match_expr, lim)
        return [dict(r) for r in conn.execute(sql, params).fetchall()]

    try:
        with _DB_LOCK:
            with _connect() as conn:
                if not is_fts5_available(conn):
                    return []
                hits = _run(conn, match_and)
                if not hits and match_or and match_or != match_and:
                    hits = _run(conn, match_or)
                return hits
    except sqlite3.Error as e:
        _log.debug("[FTS5] Lỗi truy vấn '%s': %s", query, e)
        return []


def fts_index_stats() -> dict[str, int]:
    """Đếm số bản ghi FTS5 theo từng nguồn (8 thư mục + knowledge + total)."""
    stats: dict[str, int] = {src: 0 for src in _LOOKUP_SOURCES}
    stats["knowledge"] = 0
    stats["total"] = 0
    try:
        with _DB_LOCK:
            with _connect() as conn:
                if not is_fts5_available(conn):
                    return stats
                rows = conn.execute(
                    f"SELECT source_type, COUNT(*) AS cnt FROM {_FTS_TABLE} GROUP BY source_type"
                ).fetchall()
                for r in rows:
                    st = str(r["source_type"])
                    cnt = int(r["cnt"])
                    stats[st] = cnt
                    stats["total"] += cnt
    except sqlite3.Error as e:
        _log.debug("[FTS5] Lỗi thống kê FTS5: %s", e)
    return stats
