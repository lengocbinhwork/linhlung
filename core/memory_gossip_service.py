from __future__ import annotations
"""Hồ sơ thành viên chi tiết, hóng chuyện (gossip) & suy nghĩ nhân vật tách từ core/memory_engine.py."""

import re
import time as _time
from datetime import datetime, timedelta
from typing import Any

import threading
from collections import deque as _deque
from core.logger_setup import get_logger
from shared.errors import DB_IO_ERRORS
_GOSSIP_LOCK = threading.Lock()
_GOSSIP_BUFFER: _deque[dict] = _deque(maxlen=25)
from services.db_core import _DB_LOCK, _connect
from datetime import timezone
_VN_TZ = timezone(timedelta(hours=7))
def vn_now() -> datetime:
    return datetime.now(_VN_TZ)
def _now_iso() -> str:
    return datetime.now(_VN_TZ).strftime('%Y-%m-%d %H:%M:%S')

_log = get_logger("memory_engine")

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

def _resync_knowledge_fts(conn) -> None:
    """Dựng lại chỉ mục FTS5 của knowledge sau khi xoá/tỉa bớt dòng."""
    try:
        from services.fts_search import sync_all_knowledge_fts

        sync_all_knowledge_fts(conn=conn)
    except DB_IO_ERRORS:
        _log.debug("Dựng lại FTS knowledge thất bại (bỏ qua)", exc_info=True)


def delete_knowledge_by_id(item_id: int) -> bool:
    with _DB_LOCK:
        with _connect() as conn:
            cur = conn.execute("DELETE FROM knowledge WHERE id = ?", (int(item_id),))
            if cur.rowcount > 0:
                # FTS5 không tự đồng bộ theo bảng gốc: phải dựng lại chỉ mục, nếu không
                # mục vừa xoá vẫn được trả về từ search_fts và vẫn được nạp vào prompt AI.
                _resync_knowledge_fts(conn)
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
                except (ValueError, TypeError) as _dt_err:
                    _log.info("%s", f"[MEMORY] Bỏ qua updated_at không hợp lệ '{raw_dt}': {_dt_err}")
                    continue
            if stale_ids:
                conn.executemany("DELETE FROM knowledge WHERE id = ?", stale_ids)
                _resync_knowledge_fts(conn)
                conn.commit()
                removed = len(stale_ids)
    return removed


_THOUGHT_COOLDOWN_SEC = 60.0

def _normalize_thought_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).lower()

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
    now_dt = vn_now()
    now_str = now_dt.strftime("%Y-%m-%d %H:%M")
    norm_th = _normalize_thought_text(clean_th)
    keep_n = max(1, int(max_keep))
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT thought, created_at FROM character_thoughts WHERE char_key = ? ORDER BY id DESC LIMIT ?",
                (clean_ck, keep_n),
            ).fetchall()
            if rows:
                # Chống lưu lặp: LLM hay nhả lại y hệt suy nghĩ cũ, so với toàn bộ bản ghi còn giữ.
                for r in rows:
                    if _normalize_thought_text(str(r["thought"] or "")) == norm_th:
                        return False
                # Giãn cách tối thiểu 60 giây giữa hai suy nghĩ liên tiếp của cùng nhân vật.
                latest_at = str(rows[0]["created_at"] or "").strip()
                try:
                    latest_dt = datetime.strptime(latest_at, "%Y-%m-%d %H:%M").replace(tzinfo=_VN_TZ)
                except (ValueError, TypeError):
                    latest_dt = None
                if latest_dt is not None:
                    age = (now_dt - latest_dt).total_seconds()
                    if 0 <= age < _THOUGHT_COOLDOWN_SEC:
                        return False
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
