from core.logger_setup import get_logger
_log = get_logger("memory_engine")

import json
import os
import random
import re
import sqlite3
import threading
import unicodedata
from typing import Any

from core.config import (
    DB_PATH,
    KNOWLEDGE_SNAPSHOT_FILE,
    LOG_DIR,
    MAX_HISTORY_LEN,
    MAX_KNOWLEDGE_ITEMS,
    MAX_LOG_FILES_TO_SCAN,
    MAX_LOG_LINES_PER_FILE,
    get_characters_config,
)
from services.db_core import (
    _DB_LOCK,
    _connect,
    create_db_backup,
    get_pragma_status,
    init_db as _init_db_core,
)
from community.game_search import (
    _quest_name_variants,
    _strip_vn_accents,
    has_exact_quest_match,
    search_ky_ngo_context,
    search_nhan_gian_context,
)
from services.utils import (
    _GENERIC_QUERY_WORDS,
    extract_search_keywords,
    is_clean_knowledge_entry,
    resolve_target_date_from_query,
    strip_emojis_and_urls,
    vn_now,
    write_daily_log,
)

_ROLLING_SUMMARY_CACHE: str = ""
_RECENT_TOPICS: list[str] = []


def init_db() -> None:
    _init_db_core(on_after_init=_refresh_rolling_summary_sync)


# ==============================================================================
# KNOWLEDGE TABLE
# ==============================================================================
def upsert_knowledge_item(
    category: str,
    subject: str,
    fact: str,
    source: str = "",
    pinned: int = 0,
    score: int = 1,
) -> bool:
    clean_fact = re.sub(r"\s+", " ", (fact or "").strip())[:450]
    if not is_clean_knowledge_entry(subject, clean_fact, source):
        return False
    clean_cat = (category or "chung").strip() or "chung"
    clean_sub = (subject or "").strip()[:120]
    now_str = vn_now().strftime("%Y-%m-%d %H:%M")

    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute("SELECT id, fact, subject, pinned, score FROM knowledge").fetchall()
            low_fact = clean_fact.lower()
            for r in rows:
                ex_fact = str(r["fact"] or "").lower()
                ex_sub = str(r["subject"] or "").strip().lower()
                same_member_unpinned = (
                    clean_cat == "thanh_vien"
                    and clean_sub
                    and ex_sub == clean_sub.lower()
                    and int(r["pinned"] or 0) == 0
                    and int(pinned) == 0
                    and (
                        (any(w in low_fact for w in ("phái", "chức", "role", "đệ tử", "các chủ", "phong chủ"))
                         and any(w in ex_fact for w in ("phái", "chức", "role", "đệ tử", "các chủ", "phong chủ")))
                        or ("tên ingame" in low_fact and "tên ingame" in ex_fact)
                    )
                )
                if low_fact == ex_fact or same_member_unpinned or (len(low_fact) > 18 and (low_fact in ex_fact or ex_fact in low_fact)):
                    new_fact = clean_fact if ("tên ingame" in low_fact and "tên ingame" in ex_fact) or len(clean_fact) >= len(str(r["fact"])) else r["fact"]
                    new_pinned = max(int(r["pinned"] or 0), int(pinned))
                    new_score = max(int(r["score"] or 1), int(score)) + (1 if pinned else 0)
                    conn.execute(
                        """
                        UPDATE knowledge
                        SET category=?, subject=?, fact=?, source=?, pinned=?, score=?, updated_at=?
                        WHERE id=?
                        """,
                        (clean_cat, clean_sub or r["subject"], new_fact, source, new_pinned, new_score, now_str, r["id"]),
                    )
                    conn.commit()
                    return True

            conn.execute(
                """
                INSERT INTO knowledge (category, subject, fact, source, pinned, score, updated_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (clean_cat, clean_sub, clean_fact, source, int(pinned), int(score), now_str, now_str),
            )
            # Giữ giới hạn MAX_KNOWLEDGE_ITEMS (ưu tiên giữ mục pinned và score cao)
            total = conn.execute("SELECT COUNT(*) FROM knowledge").fetchone()[0]
            if total > MAX_KNOWLEDGE_ITEMS:
                excess = total - MAX_KNOWLEDGE_ITEMS
                conn.execute(
                    """
                    DELETE FROM knowledge
                    WHERE id IN (
                        SELECT id FROM knowledge
                        WHERE pinned = 0
                        ORDER BY score ASC, id ASC
                        LIMIT ?
                    )
                    """,
                    (excess,),
                )
            conn.commit()
            return True


def list_knowledge(limit: int = MAX_KNOWLEDGE_ITEMS) -> list[dict[str, Any]]:
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute(
                """
                SELECT id, category, subject, fact, source, pinned, score, updated_at
                FROM knowledge
                ORDER BY pinned DESC, score DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]


def count_knowledge() -> int:
    with _DB_LOCK:
        with _connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM knowledge").fetchone()[0])


def format_relevant_knowledge(query_text: str, stopwords: set[str] | None = None, limit: int = 5) -> str:
    items = list_knowledge(limit=MAX_KNOWLEDGE_ITEMS)
    if not items:
        return ""
    keywords = extract_search_keywords(query_text, stopwords)
    if not keywords:
        return "\n".join(f"- {x['fact']}" for x in items[:limit])

    q_low = (query_text or "").lower()
    asking_pet = any(w in q_low for w in ("bắt thú", "trân thú", "thú cưng", "thú cưỡi"))
    asking_ng = any(w in q_low for w in ("nhân gian", "nhan gian"))
    asking_kn = any(w in q_low for w in ("kỳ ngộ", "ky ngo", "đại cát", "trung cát", "tiểu cát"))
    scored: list[tuple[int, str]] = []
    for x in items:
        hay = f"{x.get('subject', '')} {x.get('fact', '')}".lower()
        if not asking_pet and ("bắt thú" in hay or "trân thú" in hay):
            continue
        if asking_ng and "nhân gian" not in hay:
            continue
        if asking_kn and not any(w in hay for w in ("kỳ ngộ", "đại cát", "trung cát", "tiểu cát", "hung")):
            continue
        hits = sum(2 for kw in keywords if kw in hay)
        if hits > 0:
            bonus = (3 if x.get("pinned") else 0) + min(3, int(x.get("score") or 1) // 2)
            scored.append((hits + bonus, x["fact"]))
    scored.sort(key=lambda t: t[0], reverse=True)
    return "\n".join(f"- {fact}" for _, fact in scored[:limit])


def has_specific_knowledge_match(query_text: str, stopwords: set[str] | None = None) -> bool:
    ky_ctx, _ = search_ky_ngo_context(query_text)
    if ky_ctx:
        return True
    ng_ctx, _ = search_nhan_gian_context(query_text)
    if ng_ctx:
        return True
    items = list_knowledge(limit=MAX_KNOWLEDGE_ITEMS)
    if not items:
        return False
    q_low = (query_text or "").lower()
    asking_pet = any(w in q_low for w in ("bắt thú", "trân thú", "thú cưng", "thú cưỡi"))
    asking_ky_ngo = any(w in q_low for w in ("kỳ ngộ", "ky ngo", "đại cát", "trung cát", "tiểu cát"))
    asking_nhan_gian = any(w in q_low for w in ("nhân gian", "nhan gian"))
    asking_hong_tran = any(w in q_low for w in ("hồng trần", "hong tran"))
    extra_generic = {"nhân", "gian", "hồng", "trần", "nội", "công", "tuyệt", "kỹ", "biện", "kinh", "hàng", "châu", "từ"}
    all_kws = extract_search_keywords(query_text, stopwords)
    specific_kws = [k for k in all_kws if k not in _GENERIC_QUERY_WORDS and k not in extra_generic and len(k) >= 2]
    target_kws = specific_kws if specific_kws else all_kws
    if not target_kws:
        return False
    needed_hits = len(specific_kws) if 1 <= len(specific_kws) <= 2 else (2 if len(specific_kws) >= 3 else len(target_kws))
    for item in items:
        hay = f"{item.get('subject', '')} {item.get('fact', '')}".lower()
        if not asking_pet and ("bắt thú" in hay or "trân thú" in hay):
            continue
        if asking_ky_ngo and not any(w in hay for w in ("kỳ ngộ", "đại cát", "trung cát", "tiểu cát", "hung")):
            continue
        if asking_nhan_gian and "nhân gian" not in hay:
            continue
        if asking_ky_ngo and "dong cuc hai" in _strip_vn_accents(q_low):
            if "dong cuc hai" not in _strip_vn_accents(hay):
                continue
        if asking_hong_tran and "hồng trần" not in hay:
            continue
        hits = sum(1 for kw in target_kws if re.search(rf"\b{re.escape(kw)}\b", hay))
        if hits >= needed_hits:
            return True
    return False


def export_knowledge_snapshot(filepath: str = KNOWLEDGE_SNAPSHOT_FILE) -> str:
    import logging
    _snap_log = logging.getLogger("linhlung.memory_engine")
    new_items = list_knowledge(limit=MAX_KNOWLEDGE_ITEMS)
    existing_items: list[dict[str, Any]] = []
    if os.path.exists(filepath):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, list):
                existing_items = [x for x in loaded if isinstance(x, dict)]
        except Exception as exc:
            _snap_log.warning("[SNAPSHOT] Không đọc được snapshot cũ %s: %s", filepath, exc)

    def _entry_key(item: dict[str, Any]) -> tuple[str, str]:
        return (
            str(item.get("category") or "").strip().lower(),
            str(item.get("subject") or "").strip().lower(),
        )

    old_count = len(existing_items)
    new_count = len(new_items)
    if old_count > 0 and new_count < old_count * 0.8:
        _snap_log.warning(
            "[SNAPSHOT] CẢNH BÁO: số bản ghi DB giảm >20%% (%d -> %d). Đã giữ lại dữ liệu cũ theo cơ chế merge (category, subject).",
            old_count,
            new_count,
        )
        merged_map: dict[tuple[str, str], dict[str, Any]] = {}
        for item in existing_items:
            merged_map[_entry_key(item)] = item
        for item in new_items:
            merged_map[_entry_key(item)] = item
        items = list(merged_map.values())
    else:
        items = new_items
    os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
    tmp_path = f"{filepath}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, filepath)
    return filepath


# ==============================================================================
# MEMBER PROFILES TABLE
# ==============================================================================
_KNOWN_SECTS = (
    "Huyền Cơ",
    "Cửu Linh",
    "Huyết Hà",
    "Thiết Y",
    "Tố Vấn",
    "Thần Tương",
    "Toái Mộng",
    "Long Ngâm",
    "Triều Quang",
    "Thương Lan",
)


def _canonical_member_key(name: str) -> str:
    clean = re.sub(r"\([^)]*\)", "", name or "").strip().lower()
    clean = re.sub(r"\s+", " ", clean)
    return clean


def upsert_member_profile(
    display_name: str,
    discord_id: str = "",
    roles: str = "",
    sect: str = "",
    notes: str = "",
) -> bool:
    clean_disp = re.sub(r"\([^)]*\)", "", display_name or "").strip()
    if not clean_disp or clean_disp.lower() in {"jessica", "ayin", "system", "hệ thống", "ẩn danh"}:
        return False
    canon = _canonical_member_key(clean_disp)
    if not canon:
        return False
    detected_sect = sect.strip()
    if not detected_sect and roles:
        for s in _KNOWN_SECTS:
            if s.lower() in roles.lower():
                detected_sect = s
                break
    now_str = vn_now().strftime("%Y-%m-%d %H:%M")

    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute(
                "SELECT * FROM member_profiles WHERE canonical_name=?",
                (canon,),
            ).fetchone()
            if row:
                new_did = discord_id.strip() or row["discord_id"]
                new_roles = roles.strip() or row["roles"]
                new_sect = detected_sect or row["sect"]
                new_notes = notes.strip() or row["notes"]
                conn.execute(
                    """
                    UPDATE member_profiles
                    SET display_name=?, discord_id=?, roles=?, sect=?, notes=?, updated_at=?
                    WHERE id=?
                    """,
                    (clean_disp, new_did, new_roles, new_sect, new_notes, now_str, row["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO member_profiles (canonical_name, display_name, discord_id, roles, sect, notes, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (canon, clean_disp, discord_id.strip(), roles.strip(), detected_sect, notes.strip(), now_str),
                )
            conn.commit()
            return True


def upsert_member_ingame(
    discord_id: str,
    discord_name: str,
    ingame_name: str,
    roles: str = "",
) -> tuple[str, str, str]:
    clean_ign = re.sub(r"\s+", " ", (ingame_name or "").strip())[:60]
    clean_disp = re.sub(r"\s+", " ", (discord_name or "").strip())[:80]
    clean_did = str(discord_id or "").strip()
    if not clean_ign or not (clean_disp or clean_did):
        return ("invalid", "", "")
    canon = _canonical_member_key(clean_disp) if clean_disp else f"id_{clean_did}"
    now_str = vn_now().strftime("%Y-%m-%d %H:%M")
    detected_sect = ""
    if roles:
        for s in _KNOWN_SECTS:
            if s.lower() in roles.lower():
                detected_sect = s
                break

    status = "created"
    old_ign = ""
    with _DB_LOCK:
        with _connect() as conn:
            row = None
            if clean_did:
                row = conn.execute("SELECT * FROM member_profiles WHERE discord_id=?", (clean_did,)).fetchone()
            if not row and clean_disp:
                row = conn.execute("SELECT * FROM member_profiles WHERE canonical_name=?", (canon,)).fetchone()
            if row:
                old_ign = str(row["ingame_name"] or "").strip()
                if old_ign == clean_ign:
                    status = "unchanged"
                elif old_ign:
                    status = "updated"
                else:
                    status = "created"
                new_roles = roles.strip() or row["roles"]
                new_sect = detected_sect or row["sect"]
                conn.execute(
                    """
                    UPDATE member_profiles
                    SET display_name=?, discord_id=?, roles=?, sect=?, ingame_name=?, updated_at=?
                    WHERE id=?
                    """,
                    (clean_disp or row["display_name"], clean_did or row["discord_id"], new_roles, new_sect, clean_ign, now_str, row["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO member_profiles (canonical_name, display_name, discord_id, roles, sect, notes, ingame_name, updated_at)
                    VALUES (?, ?, ?, ?, ?, '', ?, ?)
                    """,
                    (canon, clean_disp, clean_did, roles.strip(), detected_sect, clean_ign, now_str),
                )
            conn.commit()

    subj = clean_disp or clean_ign
    upsert_knowledge_item(
        "thanh_vien",
        subj,
        f"{subj} có tên ingame là {clean_ign}.",
        source="nhap-mon-bao-danh",
        pinned=0,
        score=2,
    )
    return (status, old_ign, clean_ign)


def get_member_profiles(query: str = "", limit: int = 10) -> list[dict[str, Any]]:
    q = (query or "").strip().lower()
    with _DB_LOCK:
        with _connect() as conn:
            if q:
                rows = conn.execute(
                    """
                    SELECT display_name, discord_id, roles, sect, notes, ingame_name, updated_at
                    FROM member_profiles
                    WHERE lower(display_name) LIKE ? OR lower(ingame_name) LIKE ? OR lower(roles) LIKE ? OR lower(sect) LIKE ?
                    ORDER BY updated_at DESC, id DESC
                    LIMIT ?
                    """,
                    (f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%", limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT display_name, discord_id, roles, sect, notes, ingame_name, updated_at
                    FROM member_profiles
                    ORDER BY updated_at DESC, id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]


# ==============================================================================
# SHORT MEMORY + ROLLING SUMMARY (~450-600 KÝ TỰ)
# ==============================================================================
def _refresh_rolling_summary_sync() -> str:
    global _ROLLING_SUMMARY_CACHE
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute(
                """
                SELECT speaker, text, time_str
                FROM short_memory
                ORDER BY id DESC
                LIMIT 18
                """
            ).fetchall()
    if not rows:
        _ROLLING_SUMMARY_CACHE = ""
        return ""

    parts: list[str] = []
    for r in reversed(rows):
        spk = re.sub(r"\([^)]*\)", "", str(r["speaker"] or "")).strip() or "Ẩn danh"
        txt = strip_emojis_and_urls(str(r["text"] or ""))
        txt = re.sub(r"\(Đang trả lời/reply.*?\)", "", txt).strip()
        txt = re.sub(r"\|.*$", "", txt).strip()
        if not txt:
            continue
        snippet = txt[:75].rstrip() + ("..." if len(txt) > 75 else "")
        parts.append(f"{spk}: {snippet}")

    summary = " | ".join(parts)
    if len(summary) > 580:
        summary = summary[-580:]
        first_sep = summary.find(" | ")
        if 0 <= first_sep < 120:
            summary = summary[first_sep + 3:]
    _ROLLING_SUMMARY_CACHE = summary.strip()
    return _ROLLING_SUMMARY_CACHE


def get_rolling_summary() -> str:
    if not _ROLLING_SUMMARY_CACHE:
        return _refresh_rolling_summary_sync()
    return _ROLLING_SUMMARY_CACHE


def append_memory(speaker: str, text: str, log_tag: str = "CHAT", write_log: bool = True):
    clean = (text or "").strip()
    if not clean:
        return
    now = vn_now()
    time_str = now.strftime("%H:%M %d/%m")
    created_at = now.strftime("%Y-%m-%d %H:%M:%S")
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute(
                """
                INSERT INTO short_memory (speaker, text, time_str, log_tag, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (speaker.strip() or "Ẩn danh", clean[:500], time_str, log_tag, created_at),
            )
            total = conn.execute("SELECT COUNT(*) FROM short_memory").fetchone()[0]
            if total > MAX_HISTORY_LEN:
                excess = total - MAX_HISTORY_LEN
                conn.execute(
                    """
                    DELETE FROM short_memory
                    WHERE id IN (SELECT id FROM short_memory ORDER BY id ASC LIMIT ?)
                    """,
                    (excess,),
                )
            conn.commit()
    _refresh_rolling_summary_sync()
    if write_log:
        write_daily_log(speaker, clean, tag=log_tag)


def format_history(limit: int = 12) -> str:
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute(
                """
                SELECT speaker, text, time_str
                FROM short_memory
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
    if not rows:
        return "Chưa có đoạn trò chuyện gần đây."
    lines = [
        f"[{r['time_str']}] {r['speaker']}: {r['text']}"
        for r in reversed(rows)
    ]
    summary = get_rolling_summary()
    if summary and len(summary) >= 60:
        return f"[Tóm tắt mạch chuyện gần đây ({len(summary)} ký tự)]: {summary}\n\n" + "\n".join(lines)
    return "\n".join(lines)


def pick_topic() -> str:
    topics = get_characters_config().get("TOPICS") or ["nhịp sinh hoạt bang hội Linh Lung"]
    avail = [t for t in topics if t not in _RECENT_TOPICS[-3:]] or topics
    chosen = random.choice(avail)
    _RECENT_TOPICS.append(chosen)
    if len(_RECENT_TOPICS) > 10:
        del _RECENT_TOPICS[:-10]
    return chosen


def search_historical_context(query: str, stopwords: set[str] | None = None, max_results: int = 8) -> str:
    keywords = extract_search_keywords(query, stopwords)
    target_date = resolve_target_date_from_query(query)
    scored: list[tuple[int, str]] = []
    cap = max_results * 3

    for item in list_knowledge(limit=MAX_KNOWLEDGE_ITEMS):
        sc = sum(3 for kw in keywords if kw in f"{item.get('subject', '')} {item.get('fact', '')}".lower())
        if sc > 0:
            scored.append((sc + 2, f"[Tri thức đã lưu - {item.get('updated_at', '')}] {item.get('fact', '')}"))
            if len(scored) >= cap:
                break

    if os.path.exists(LOG_DIR) and len(scored) < cap:
        files = sorted([f for f in os.listdir(LOG_DIR) if f.startswith("chat_log_") and f.endswith(".txt")], reverse=True)
        if target_date:
            tfile = f"chat_log_{target_date}.txt"
            if os.path.exists(os.path.join(LOG_DIR, tfile)):
                files = [tfile] + [f for f in files if f != tfile]
        for fname in files[:MAX_LOG_FILES_TO_SCAN]:
            if len(scored) >= cap:
                break
            is_day = bool(target_date and target_date in fname)
            try:
                with open(os.path.join(LOG_DIR, fname), "r", encoding="utf-8") as f:
                    lines = f.readlines()[-MAX_LOG_LINES_PER_FILE:]
                for raw in reversed(lines):
                    line = raw.strip()
                    if not line or "[SYS]" in line or "[LEARN]" in line:
                        continue
                    if is_day and not keywords:
                        scored.append((5, line[:260]))
                        if len([x for x in scored if x[0] == 5]) >= 12:
                            break
                        continue
                    sc = sum(2 for kw in keywords if kw in line.lower()) + (2 if is_day else 0)
                    if sc > 0:
                        scored.append((sc, line[:260]))
                        if len(scored) >= cap:
                            break
            except Exception as _log_err:
                _log.info("%s", f'[MEMORY] Bỏ qua file log lỗi: {_log_err}')
                continue

    if not scored:
        return ""
    scored.sort(key=lambda x: x[0], reverse=True)
    seen, out = set(), []
    for _, line in scored:
        if line[-120:] not in seen:
            seen.add(line[-120:])
            out.append(line)
        if len(out) >= max_results:
            break
    return "\n".join(out)


# ==============================================================================
# MIGRATION TỪ DỮ LIỆU CŨ (learned_knowledge.json + memory_state.json)
# ==============================================================================
_SEEDED_GUILD_KNOWLEDGE = [
    (
        "quy_uoc_bang",
        "Sổ Năng Động Bang",
        "Sổ Năng Động Bang tổng hợp các hoạt động hằng ngày và hằng tuần của bang Linh Lung: Vận Chuyển Bang (1/1 mỗi ngày, làm mới 05:00), Phiêu Bạt Giang Hồ (0/2 mỗi tuần, làm mới 05:00 Thứ Hai), Bang Hội Khiêu Chiến (Nhiệm Vụ Ngày, mở 05:00 mỗi ngày, cá nhân - khuyến khích cùng bang tổ đội tham gia), Giải Đấu Bang Hội (mở 20:00 Thứ Bảy).",
        "seed_spec",
        1,
        10,
    ),
    (
        "meo_game",
        "Côn Lôn Băng Quỳnh",
        "Côn Lôn Băng Quỳnh gồm 60 điểm thu thập trải đều trên 7 khu vực tại bản đồ Côn Lôn Hư (Nghịch Thủy Hàn); khi thành viên hỏi chi tiết tọa độ Băng Quỳnh, ưu tiên đối chiếu kho tri thức đã ghim.",
        "seed_spec",
        1,
        10,
    ),
    (
        "meo_game",
        "Côn Lôn Hư - Kỳ ngộ & Tọa độ",
        "Các mốc tọa độ Côn Lôn Hư từng ghi nhận trong bang: kỳ ngộ Đại Cát đốt lửa (794, 1874), cầu treo (1184, 935), Cát Uyên Phong (1271, 966), kỳ ngộ Trung Cát sau Phượng Minh Cửu Thiên (951, 1147), đút quả cho khỉ (1441, 829), ngâm hồ (1476, 816).",
        "memory_state_extract",
        1,
        8,
    ),
]


def migrate_legacy_data(
    learned_path: str | None = None,
    memory_path: str | None = None,
) -> dict[str, int]:
    init_db()
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute("DELETE FROM knowledge")
            conn.commit()
    stats = {
        "knowledge_loaded": 0,
        "knowledge_rejected": 0,
        "knowledge_seeded": 0,
        "profiles_migrated": 0,
        "short_memory_migrated": 0,
    }

    # 1. Seed tri thức chuẩn (ghim)
    for cat, sub, fact, src, pinned, score in _SEEDED_GUILD_KNOWLEDGE:
        if upsert_knowledge_item(cat, sub, fact, source=src, pinned=pinned, score=score):
            stats["knowledge_seeded"] += 1

    # 2. Migrate learned_knowledge.json nếu tồn tại
    if learned_path and os.path.exists(learned_path):
        try:
            with open(learned_path, "r", encoding="utf-8") as f:
                raw_k = json.load(f)
            if isinstance(raw_k, list):
                for item in raw_k:
                    if not isinstance(item, dict):
                        stats["knowledge_rejected"] += 1
                        continue
                    fact = str(item.get("fact", "")).strip()
                    subj = str(item.get("subject", "")).strip()
                    cat = str(item.get("category", "chung")).strip() or "chung"
                    src = str(item.get("source", "legacy")).strip()
                    if not is_clean_knowledge_entry(subj, fact, src):
                        stats["knowledge_rejected"] += 1
                        continue
                    if cat == "thanh_vien" and subj:
                        m_role = re.search(r"\[Role:\s*([^\]]+)\]", fact)
                        roles_txt = m_role.group(1).strip() if m_role else ""
                        upsert_member_profile(subj, roles=roles_txt, notes=fact)
                    pinned = 1 if any(k in f"{subj} {fact}".lower() for k in ("băng quỳnh", "sổ năng động bang")) else 0
                    score = 5 if pinned else 2
                    if upsert_knowledge_item(cat, subj, fact, source=src, pinned=pinned, score=score):
                        stats["knowledge_loaded"] += 1
                    else:
                        stats["knowledge_rejected"] += 1
        except Exception as e:
            _log.info("%s", f'[MIGRATE] Lỗi đọc {learned_path}: {e}')

    # 3. Migrate memory_state.json nếu tồn tại
    if memory_path and os.path.exists(memory_path):
        try:
            with open(memory_path, "r", encoding="utf-8") as f:
                raw_m = json.load(f)
            mem_list = raw_m.get("recent_memory", []) if isinstance(raw_m, dict) else (raw_m if isinstance(raw_m, list) else [])
            seen_profiles: set[str] = set()
            with _DB_LOCK:
                with _connect() as conn:
                    conn.execute("DELETE FROM short_memory")
                    conn.commit()
            for entry in mem_list[-MAX_HISTORY_LEN:]:
                if not isinstance(entry, dict):
                    continue
                spk = str(entry.get("speaker", "Ẩn danh")).strip() or "Ẩn danh"
                txt = str(entry.get("text", "")).strip()
                tstr = str(entry.get("time", "")).strip()
                if not txt:
                    continue
                # Tách thông tin profile thành viên từ speaker dạng "Tên (Role1, Role2, Môn phái)"
                m_prof = re.match(r"^([^()]+?)\s*\(([^)]+)\)$", spk)
                if m_prof:
                    pname = m_prof.group(1).strip()
                    proles = m_prof.group(2).strip()
                    if upsert_member_profile(pname, roles=proles):
                        canon = _canonical_member_key(pname)
                        if canon not in seen_profiles:
                            seen_profiles.add(canon)
                            stats["profiles_migrated"] += 1

                # Nạp vào short_memory (không ghi đè log ngày cũ)
                with _DB_LOCK:
                    with _connect() as conn:
                        conn.execute(
                            "INSERT INTO short_memory (speaker, text, time_str, log_tag, created_at) VALUES (?, ?, ?, ?, ?)",
                            (spk, txt[:500], tstr, "MIGRATE", vn_now().strftime("%Y-%m-%d %H:%M:%S")),
                        )
                        conn.commit()
                stats["short_memory_migrated"] += 1
            _refresh_rolling_summary_sync()
        except Exception as e:
            _log.info("%s", f'[MIGRATE] Lỗi đọc {memory_path}: {e}')

    export_knowledge_snapshot()
    return stats

import time as _time
import unicodedata
from collections import deque as _deque

_GOSSIP_LOCK = threading.Lock()
_GOSSIP_BUFFER: _deque[dict] = _deque(maxlen=25)




def get_member_profile_by_id(discord_id: str) -> dict[str, str] | None:
    """Lấy hồ sơ thành viên (tên ingame đã khai báo, môn phái, role) theo Discord ID."""
    clean_did = str(discord_id or "").strip()
    if not clean_did:
        return None
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute(
                """
                SELECT display_name, discord_id, roles, sect, notes, ingame_name, updated_at
                FROM member_profiles
                WHERE discord_id=?
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (clean_did,),
            ).fetchone()
            if not row:
                return None
            return {
                "display_name": str(row["display_name"] or ""),
                "discord_id": str(row["discord_id"] or ""),
                "roles": str(row["roles"] or ""),
                "sect": str(row["sect"] or ""),
                "notes": str(row["notes"] or ""),
                "ingame_name": str(row["ingame_name"] or ""),
                "updated_at": str(row["updated_at"] or ""),
            }


def record_gossip_message(
    speaker: str,
    roles_str: str,
    text: str,
    ingame_name: str = "",
    source_channel: str = "",
    sect: str = "",
):
    clean = (text or "").strip()
    if not clean:
        return
    with _GOSSIP_LOCK:
        _GOSSIP_BUFFER.append(
            {
                "speaker": str(speaker or "Thành viên").strip(),
                "roles": str(roles_str or "").strip(),
                "ingame_name": str(ingame_name or "").strip(),
                "sect": str(sect or "").strip(),
                "source_channel": str(source_channel or "").strip(),
                "text": clean[:280],
                "ts": _time.time(),
                "shared": False,
            }
        )


def pop_unshared_gossip(limit: int = 2, max_age_sec: float = 21600.0) -> list[dict]:
    now = _time.time()
    picked: list[dict] = []
    with _GOSSIP_LOCK:
        for item in reversed(_GOSSIP_BUFFER):
            if len(picked) >= limit:
                break
            if not item.get("shared") and (now - float(item.get("ts", 0))) <= max_age_sec:
                item["shared"] = True
                picked.append(dict(item))
    picked.reverse()
    return picked


def get_recent_gossip_context(limit: int = 5, max_age_sec: float = 21600.0) -> str:
    now = _time.time()
    with _GOSSIP_LOCK:
        items = [
            dict(x)
            for x in _GOSSIP_BUFFER
            if (now - float(x.get("ts", 0))) <= max_age_sec
        ][-limit:]
    if not items:
        return ""
    lines = []
    for x in items:
        parts = []
        if x.get("ingame_name"):
            parts.append(f"Ingame: {x['ingame_name']}")
        if x.get("sect"):
            parts.append(f"Phái: {x['sect']}")
        if x.get("roles") and x["roles"] != "Thành viên":
            parts.append(f"Role: {x['roles']}")
        meta = f" ({' | '.join(parts)})" if parts else ""
        src = f"[{x['source_channel']}] " if x.get("source_channel") else ""
        lines.append(f"- {src}{x['speaker']}{meta}: '{x['text']}'")
    return "\n".join(lines)

def delete_knowledge_by_id(item_id: int) -> bool:
    with _DB_LOCK:
        with _connect() as conn:
            cur = conn.execute("DELETE FROM knowledge WHERE id = ?", (int(item_id),))
            conn.commit()
            return cur.rowcount > 0


def cleanup_stale_unpinned_knowledge(days: int = 21) -> int:
    from datetime import timedelta
    cutoff_dt = vn_now() - timedelta(days=max(1, int(days)))
    removed = 0
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT id, updated_at FROM knowledge WHERE pinned = 0 AND score <= 1"
            ).fetchall()
            stale_ids = []
            for r in rows:
                raw_dt = str(r["updated_at"] or "").strip()
                try:
                    dt = vn_now().strptime(raw_dt, "%Y-%m-%d %H:%M").replace(tzinfo=vn_now().tzinfo)
                    if dt < cutoff_dt:
                        stale_ids.append((r["id"],))
                except Exception as _dt_err:
                    _log.info("%s", f"[MEMORY] Bỏ qua updated_at không hợp lệ '{raw_dt}': {_dt_err}")
                    continue
            if stale_ids:
                conn.executemany("DELETE FROM knowledge WHERE id = ?", stale_ids)
                conn.commit()
                removed = len(stale_ids)
    return removed


def append_character_thought(
    char_key: str,
    thought: str,
    mood: str = "",
    max_keep: int = 25,
) -> bool:
    clean_ck = (char_key or "").strip()
    clean_th = re.sub(r"\s+", " ", (thought or "").strip())[:320]
    clean_mood = re.sub(r"\s+", " ", (mood or "").strip())[:40]
    if not clean_ck or not clean_th:
        return False
    now_str = vn_now().strftime("%Y-%m-%d %H:%M")
    keep_n = max(1, int(max_keep))
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute(
                """
                INSERT INTO character_thoughts (char_key, mood, thought, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (clean_ck, clean_mood, clean_th, now_str),
            )
            conn.execute(
                """
                DELETE FROM character_thoughts
                WHERE char_key = ?
                  AND id NOT IN (
                      SELECT id FROM character_thoughts
                      WHERE char_key = ?
                      ORDER BY id DESC
                      LIMIT ?
                  )
                """,
                (clean_ck, clean_ck, keep_n),
            )
            conn.commit()
    return True


def format_character_thoughts(char_key: str, limit: int = 5) -> str:
    clean_ck = (char_key or "").strip()
    if not clean_ck:
        return ""
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute(
                """
                SELECT mood, thought, created_at
                FROM character_thoughts
                WHERE char_key = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (clean_ck, max(1, int(limit))),
            ).fetchall()
    if not rows:
        return ""
    lines = []
    for r in reversed(rows):
        m = f"[{r['mood']}] " if r["mood"] else ""
        lines.append(f"- {m}{r['thought']}")
    return "\n".join(lines)
