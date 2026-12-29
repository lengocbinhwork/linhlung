"""Vá dữ liệu tồn đọng của đợt kiểm toán pháp y v4 (29/12/2026) — an toàn, có --dry-run.

Mặc định chạy ở chế độ **dry-run** (chỉ đọc và in ra thay đổi dự kiến). Muốn ghi thật
phải truyền ``--apply`` kèm ``--backup <đường dẫn file backup>``; script sẽ:

1. Kiểm tra file backup tồn tại, > 0 byte và ``PRAGMA integrity_check = ok``.
2. Tự tạo thêm một bản snapshot an toàn của DB mục tiêu trong ``<thư mục DB>/backups/``
   trước khi ghi (cùng thư mục với backup định kỳ của bot).
3. Ghi trong một transaction duy nhất (rollback nếu lỗi giữa chừng).

Khuyến nghị dừng bot (hoặc chạy trên bản sao) trước khi ``--apply`` để tránh ghi đè
WAL từ tiến trình đang chạy.

Các hạng mục (chọn bằng cờ, hoặc ``--all``):

* ``--fix-rounds``         Sửa ``game_rounds.round_id='r70yir'``: cột ``channel_id`` đang
                           ghép sai ``channel_id + discord_id`` (39 chữ số) -> kênh thật.
* ``--clean-short-memory`` Dọn emoji lỗi / custom emoji lạ / emoji giận-chiến đấu sai ngữ
                           cảnh khỏi ``short_memory`` (cùng hàm ``clean_broken_or_mismatched_emojis``).
* ``--purge-embed-cache``  Xóa dòng ``autochat_embedding_cache`` vector hỏng hoặc > 768 chiều.
* ``--prune-expired``      Xóa ``game_cooldowns`` có ``ready_ts < now`` và
                           ``ai_reply_cache`` có ``expires_ts < now``.
* ``--rebuild-fts``        Dựng lại FTS5 (dedupe + bỏ ghi chú rác) — chạy bằng chính
                           ``services.fts_search`` sau khi ghi xong transaction.

Ví dụ::

    python3 scripts/repair_v9_audit_db.py --db data/linhlung_memory.db --all
    python3 scripts/repair_v9_audit_db.py --db data/linhlung_memory.db --all \\
        --backup backups/linhlung_memory.db.20261229.bak --apply
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

_VN_TZ_OFFSET_SEC = 7 * 3600
_EMBED_DIM = 768
_ROUND_ID = "r70yir"
_ROUND_REAL_CHANNEL_ID = "1578032822860521523"

_ALL_ACTIONS = ("rounds", "short_memory", "embed_cache", "prune_expired", "fts")
_FLAG_TO_ACTION = {
    "--fix-rounds": "rounds",
    "--clean-short-memory": "short_memory",
    "--purge-embed-cache": "embed_cache",
    "--prune-expired": "prune_expired",
    "--rebuild-fts": "fts",
}


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    return row is not None


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    if not _table_exists(conn, table):
        return False
    return any(str(r[1]) == column for r in conn.execute(f"PRAGMA table_info({table})").fetchall())


def _speaker_char_key(speaker: str) -> str:
    low = (speaker or "").strip().lower()
    if low in {"mị tỷ", "mi ty", "char_2", "ayin"}:
        return "char_2"
    if low in {"jessica", "char_1"}:
        return "char_1"
    return ""


def verify_backup(backup_path: str | None) -> tuple[bool, str]:
    """Kiểm tra bản backup trước khi cho phép ``--apply``."""
    if not backup_path:
        return False, "Thiếu --backup <file> (bắt buộc khi --apply)."
    p = Path(backup_path)
    if not p.is_file():
        return False, f"Không tìm thấy file backup: {p}"
    if p.stat().st_size <= 0:
        return False, f"File backup rỗng: {p}"
    try:
        conn = sqlite3.connect(f"file:{p.resolve()}?mode=ro", uri=True)
        try:
            row = conn.execute("PRAGMA integrity_check").fetchone()
            ok = bool(row) and str(row[0]).lower() == "ok"
            if not ok:
                return False, f"Backup hỏng integrity_check: {row[0] if row else 'không có kết quả'}"
            if not _table_exists(conn, "game_rounds") or not _table_exists(conn, "short_memory"):
                return False, "Backup không đúng schema linhlung_memory.db (thiếu game_rounds/short_memory)."
        finally:
            conn.close()
    except sqlite3.Error as e:
        return False, f"Không đọc được backup: {e}"
    return True, f"Backup hợp lệ: {p} ({p.stat().st_size:,} bytes)"


def _snapshot_target(db_path: str) -> str:
    """Tạo bản snapshot an toàn của DB mục tiêu trước khi ghi."""
    src_path = Path(db_path).resolve()
    out_dir = src_path.parent / "backups"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = out_dir / f"pre_v9_repair_{stamp}.db"
    src = sqlite3.connect(str(src_path))
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return str(dest)


# ------------------------------------------------------------------------------
# Các hạng mục vá
# ------------------------------------------------------------------------------
def plan_rounds(conn: sqlite3.Connection) -> tuple[list[str], list[tuple[Any, ...]]]:
    msgs: list[str] = []
    updates: list[tuple[Any, ...]] = []
    if not _table_exists(conn, "game_rounds"):
        return msgs, updates
    rows = conn.execute(
        "SELECT round_id, game_type, channel_id FROM game_rounds WHERE round_id = ?",
        (_ROUND_ID,),
    ).fetchall()
    for r in rows:
        rid, gtype, cid = str(r[0]), str(r[1]), str(r[2] or "")
        if cid == _ROUND_REAL_CHANNEL_ID:
            msgs.append(f"[rounds] {rid}: channel_id đã đúng ({cid}), bỏ qua.")
            continue
        msgs.append(f"[rounds] {rid} ({gtype}): channel_id {cid!r} -> {_ROUND_REAL_CHANNEL_ID!r}")
        updates.append((_ROUND_REAL_CHANNEL_ID, rid))
    if not rows:
        msgs.append(f"[rounds] Không có ván {_ROUND_ID}.")
    return msgs, updates


def plan_short_memory(conn: sqlite3.Connection) -> tuple[list[str], list[tuple[str, int]]]:
    from services.utils import clean_broken_or_mismatched_emojis

    msgs: list[str] = []
    updates: list[tuple[str, int]] = []
    if not _table_exists(conn, "short_memory") or not _has_column(conn, "short_memory", "text"):
        return ["[short_memory] Bảng/cột không tồn tại, bỏ qua."], updates
    rows = conn.execute("SELECT id, speaker, text FROM short_memory ORDER BY id").fetchall()
    for rid, speaker, text in rows:
        before = str(text or "")
        if not before:
            continue
        cleaned = clean_broken_or_mismatched_emojis(before, _speaker_char_key(str(speaker or "")))
        if cleaned != before:
            updates.append((cleaned, int(rid)))
            msgs.append(f"[short_memory] id={rid} ({speaker}): dọn emoji lỗi/sai ngữ cảnh.")
    if not updates:
        msgs.append("[short_memory] Không có dòng nào cần dọn emoji.")
    else:
        msgs.append(f"[short_memory] Tổng cộng {len(updates)} dòng cần cập nhật.")
    return msgs, updates


def plan_embed_cache(conn: sqlite3.Connection) -> tuple[list[str], list[int]]:
    msgs: list[str] = []
    ids: list[int] = []
    if not _table_exists(conn, "autochat_embedding_cache"):
        return ["[embed_cache] Bảng không tồn tại, bỏ qua."], ids
    try:
        rows = conn.execute(
            "SELECT rowid FROM autochat_embedding_cache "
            "WHERE NOT json_valid(vector_json) OR json_array_length(vector_json) > ?",
            (_EMBED_DIM,),
        ).fetchall()
    except sqlite3.OperationalError as e:
        return [f"[embed_cache] SQLite không hỗ trợ JSON1 ({e}); bỏ qua."], ids
    ids = [int(r[0]) for r in rows]
    msgs.append(f"[embed_cache] {len(ids)} dòng vector hỏng hoặc > {_EMBED_DIM} chiều sẽ bị xóa.")
    return msgs, ids


def plan_prune_expired(conn: sqlite3.Connection, now_ts: float | None = None) -> tuple[list[str], list[tuple[str, float]]]:
    now = time.time() if now_ts is None else float(now_ts)
    msgs: list[str] = []
    picks: list[tuple[str, float]] = []
    for table, col in (("game_cooldowns", "ready_ts"), ("ai_reply_cache", "expires_ts")):
        if not _table_exists(conn, table) or not _has_column(conn, table, col):
            msgs.append(f"[prune] Bỏ qua {table} (không có bảng/cột).")
            continue
        n = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} < ?", (now,)).fetchone()[0]
        msgs.append(f"[prune] {table}: {int(n)} dòng hết hạn ({col} < {int(now)}) sẽ bị xóa.")
        picks.append((table, now))
    return msgs, picks


def plan_fts(conn: sqlite3.Connection) -> list[str]:
    msgs: list[str] = []
    if not _table_exists(conn, "knowledge_fts"):
        return ["[fts] Bảng knowledge_fts không tồn tại, bỏ qua."]
    try:
        dup = conn.execute(
            "SELECT COUNT(*) FROM (SELECT source_type, source_key, COUNT(*) c FROM knowledge_fts "
            "GROUP BY source_type, source_key HAVING c > 1)"
        ).fetchone()[0]
        total = conn.execute("SELECT COUNT(*) FROM knowledge_fts").fetchone()[0]
        msgs.append(f"[fts] Hiện có {int(total)} dòng, {int(dup)} khóa (source_type, source_key) bị trùng.")
    except sqlite3.Error as e:
        msgs.append(f"[fts] Không đọc được knowledge_fts: {e}")
    return msgs


def apply_sql_actions(
    conn: sqlite3.Connection,
    actions: set[str],
    now_ts: float | None = None,
    *,
    apply: bool = False,
) -> list[str]:
    """Lập kế hoạch (và ghi nếu ``apply=True``) các hạng mục SQL."""
    msgs: list[str] = []
    if "rounds" in actions:
        m, updates = plan_rounds(conn)
        msgs.extend(m)
        if apply and updates:
            conn.executemany("UPDATE game_rounds SET channel_id = ? WHERE round_id = ?", updates)
    if "short_memory" in actions:
        m, updates = plan_short_memory(conn)
        msgs.extend(m)
        if apply and updates:
            conn.executemany("UPDATE short_memory SET text = ? WHERE id = ?", updates)
    if "embed_cache" in actions:
        m, ids = plan_embed_cache(conn)
        msgs.extend(m)
        if apply and ids:
            conn.executemany("DELETE FROM autochat_embedding_cache WHERE rowid = ?", [(i,) for i in ids])
    if "prune_expired" in actions:
        m, picks = plan_prune_expired(conn, now_ts)
        msgs.extend(m)
        if apply:
            for table, now in picks:
                col = "ready_ts" if table == "game_cooldowns" else "expires_ts"
                conn.execute(f"DELETE FROM {table} WHERE {col} < ?", (now,))
    return msgs


def rebuild_fts(db_path: str) -> list[str]:
    """Dựng lại FTS5 từ dữ liệu JSON rồi đồng bộ lại nguồn ``knowledge`` từ bảng thật."""
    import services.db_core as db_core
    import services.fts_search as fts_search

    old_path = db_core.DB_PATH
    db_core.DB_PATH = str(db_path)
    msgs: list[str] = []
    try:
        db_core.close_all_connections()
        counts = fts_search.index_json_knowledge_sources()
        # Ghi đè phần 'knowledge' bằng chính bảng knowledge đang sống (đã dedupe + lọc rác).
        with db_core._connect() as conn:
            n_knowledge = fts_search.sync_all_knowledge_fts(conn)
            conn.commit()
            dup = conn.execute(
                "SELECT COUNT(*) FROM (SELECT source_type, source_key, COUNT(*) c FROM knowledge_fts "
                "GROUP BY source_type, source_key HAVING c > 1)"
            ).fetchone()[0]
        msgs.append(
            f"[fts] Đã dựng lại: tổng {counts.get('total', 0)} dòng JSON/snapshot, "
            f"knowledge sống {n_knowledge} dòng, còn trùng khóa: {int(dup)}."
        )
    finally:
        db_core.close_all_connections()
        db_core.DB_PATH = old_path
    return msgs


def run_repair(
    db_path: str,
    actions: set[str],
    *,
    apply: bool = False,
    backup_path: str | None = None,
    now_ts: float | None = None,
) -> list[str]:
    """Chạy (hoặc mô phỏng) các hạng mục vá. Trả về danh sách dòng mô tả."""
    p_db = Path(db_path)
    if not p_db.is_file():
        raise FileNotFoundError(f"Không tìm thấy DB: {db_path}")
    msgs: list[str] = []
    if apply:
        ok, msg = verify_backup(backup_path)
        if not ok:
            raise RuntimeError(msg)
        msgs.append(msg)
        snap = _snapshot_target(db_path)
        msgs.append(f"Đã tạo snapshot an toàn trước khi ghi: {snap}")

    sql_actions = set(actions) - {"fts"}
    if sql_actions:
        ident = str(p_db.resolve()).replace("?", "%3F").replace("#", "%23")
        uri = f"file:{ident}?mode={'rw' if apply else 'ro'}"
        conn = sqlite3.connect(uri, uri=True, isolation_level=None)
        try:
            if apply:
                conn.execute("BEGIN IMMEDIATE")
            msgs.extend(apply_sql_actions(conn, sql_actions, now_ts, apply=apply))
            if apply:
                conn.execute("COMMIT")
        finally:
            # Nếu lỗi giữa chừng, transaction chưa COMMIT sẽ tự rollback khi đóng connection.
            conn.close()

    if "fts" in actions:
        if apply:
            msgs.extend(rebuild_fts(str(p_db)))
        else:
            conn = sqlite3.connect(f"file:{p_db.resolve()}?mode=ro", uri=True)
            try:
                msgs.extend(plan_fts(conn))
            finally:
                conn.close()
    if not apply:
        msgs.append("DRY-RUN: chưa ghi thay đổi nào. Thêm --apply --backup <file> để ghi thật.")
    return msgs


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Vá dữ liệu tồn đọng đợt kiểm toán v4 (mặc định dry-run).")
    parser.add_argument("--db", default=os.environ.get("DB_PATH", str(APP_ROOT / "data" / "linhlung_memory.db")))
    parser.add_argument("--backup", default=None, help="File backup hợp lệ (bắt buộc khi --apply).")
    parser.add_argument("--apply", action="store_true", help="Ghi thật vào DB (mặc định chỉ dry-run).")
    parser.add_argument("--all", action="store_true", help="Chọn toàn bộ hạng mục.")
    for flag in _FLAG_TO_ACTION:
        parser.add_argument(flag, action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    actions = {act for flag, act in _FLAG_TO_ACTION.items() if getattr(args, flag.lstrip("-").replace("-", "_"))}
    if args.all:
        actions = set(_ALL_ACTIONS)
    if not actions:
        print("Chưa chọn hạng mục nào. Dùng --all hoặc các cờ --fix-rounds/--clean-short-memory/...")
        return 2
    try:
        msgs = run_repair(args.db, actions, apply=args.apply, backup_path=args.backup)
    except (FileNotFoundError, RuntimeError) as e:
        print(f"LỖI: {e}", file=sys.stderr)
        return 1
    for line in msgs:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
