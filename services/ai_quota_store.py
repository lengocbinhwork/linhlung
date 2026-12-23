"""Lưu trữ quota/cooldown API key, cache câu trả lời ngắn và giới hạn token/ngày theo kênh trong SQLite (Schema v14).

Chỉ phụ thuộc shared/ và services.db_core (0 phụ thuộc ngược).
Không bao giờ lưu raw API key trong SQLite — chỉ lưu dấu vân tay SHA-256 rút gọn.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from shared.logger_setup import get_logger
from services.db_core import _DB_LOCK, _connect

_log = get_logger("ai_quota_store")
_VN_TZ = timezone(timedelta(hours=7))

DEFAULT_REPLY_CACHE_TTL_SEC = float(os.getenv("AI_REPLY_CACHE_TTL_SEC", "120") or 120)
DEFAULT_DAILY_TOKEN_LIMIT_PER_CHANNEL = int(os.getenv("AI_DAILY_TOKEN_LIMIT_PER_CHANNEL", "0") or 0)


def _today_str() -> str:
    return datetime.now(_VN_TZ).strftime("%Y-%m-%d")


def estimate_tokens(text: str) -> int:
    """Ước lượng nhẹ số token từ độ dài văn bản (~4 ký tự/token)."""
    n = len(str(text or ""))
    return max(1, (n + 3) // 4) if n > 0 else 0


def get_key_fingerprint(client_obj: Any, fallback_idx: int = 0) -> str:
    """Tạo khóa định danh SHA-256 rút gọn (16 hex) cho Gemini client, không lộ API key."""
    raw = None
    for attr in ("_api_key", "api_key"):
        val = getattr(client_obj, attr, None)
        if isinstance(val, str) and val.strip():
            raw = val.strip()
            break
    if not raw:
        api_client = getattr(client_obj, "_api_client", None)
        val = getattr(api_client, "api_key", None) if api_client is not None else None
        if isinstance(val, str) and val.strip():
            raw = val.strip()
    if raw:
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"pool_{int(fallback_idx)}_{id(client_obj)}"


def set_key_cooldown(key_fp: str, duration_sec: float, reason: str = "429") -> float:
    """Lưu thời điểm hết hạn cooldown (epoch giây) vào SQLite."""
    now = time.time()
    until = now + max(1.0, float(duration_sec))
    try:
        with _DB_LOCK:
            with _connect() as conn:
                conn.execute(
                    """
                    INSERT INTO api_key_cooldowns (key_fingerprint, cooldown_until, reason, updated_ts)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(key_fingerprint) DO UPDATE SET
                        cooldown_until = excluded.cooldown_until,
                        reason = excluded.reason,
                        updated_ts = excluded.updated_ts
                    """,
                    (str(key_fp)[:64], until, str(reason)[:32], now),
                )
    except sqlite3.Error as e:
        _log.debug("[AI-QUOTA] Lỗi lưu cooldown %s: %s", key_fp, e)
    return until


def get_key_cooldown_until(key_fp: str) -> float:
    """Lấy thời điểm hết hạn cooldown (epoch giây) từ SQLite; trả 0.0 nếu sẵn sàng."""
    now = time.time()
    try:
        with _DB_LOCK:
            with _connect() as conn:
                row = conn.execute(
                    "SELECT cooldown_until FROM api_key_cooldowns WHERE key_fingerprint = ?",
                    (str(key_fp)[:64],),
                ).fetchone()
                if not row:
                    return 0.0
                val = float(row["cooldown_until"])
                return val if val > now else 0.0
    except sqlite3.Error:
        return 0.0


def get_cooling_key_count() -> int:
    """Đếm số API key hiện đang cooldown trong SQLite."""
    now = time.time()
    try:
        with _DB_LOCK:
            with _connect() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM api_key_cooldowns WHERE cooldown_until > ?",
                    (now,),
                ).fetchone()
                return int(row["cnt"]) if row else 0
    except sqlite3.Error:
        return 0


def build_reply_cache_key(
    char_key: str,
    instruction: str,
    is_guide: bool,
    knowledge_context: str = "",
    archive_context: str = "",
    media_context: str = "",
) -> str:
    payload = "|".join([
        str(char_key or ""),
        "1" if is_guide else "0",
        str(instruction or "").strip(),
        str(knowledge_context or "").strip(),
        str(archive_context or "").strip(),
        str(media_context or "").strip(),
    ])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def get_cached_reply(cache_key: str) -> str | None:
    """Đọc câu trả lời ngắn từ cache SQLite nếu còn hạn."""
    now = time.time()
    try:
        with _DB_LOCK:
            with _connect() as conn:
                row = conn.execute(
                    "SELECT reply_text, expires_ts FROM ai_reply_cache WHERE cache_key = ?",
                    (str(cache_key)[:64],),
                ).fetchone()
                if not row:
                    return None
                if float(row["expires_ts"]) <= now:
                    conn.execute("DELETE FROM ai_reply_cache WHERE cache_key = ?", (str(cache_key)[:64],))
                    return None
                return str(row["reply_text"])
    except sqlite3.Error:
        return None


def set_cached_reply(
    cache_key: str,
    char_key: str,
    reply_text: str,
    ttl_sec: float | None = None,
    max_entries: int = 200,
) -> None:
    """Lưu câu trả lời ngắn vào cache SQLite và tự dọn mục hết hạn/dư thừa."""
    ttl = DEFAULT_REPLY_CACHE_TTL_SEC if ttl_sec is None else float(ttl_sec)
    if ttl <= 0 or not reply_text:
        return
    now = time.time()
    exp = now + ttl
    try:
        with _DB_LOCK:
            with _connect() as conn:
                conn.execute("DELETE FROM ai_reply_cache WHERE expires_ts <= ?", (now,))
                conn.execute(
                    """
                    INSERT INTO ai_reply_cache (cache_key, char_key, reply_text, expires_ts, created_ts)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        reply_text = excluded.reply_text,
                        expires_ts = excluded.expires_ts,
                        created_ts = excluded.created_ts
                    """,
                    (str(cache_key)[:64], str(char_key)[:32], str(reply_text), exp, now),
                )
                cnt = int(conn.execute("SELECT COUNT(*) FROM ai_reply_cache").fetchone()[0])
                if cnt > max_entries:
                    excess = cnt - max_entries
                    conn.execute(
                        """
                        DELETE FROM ai_reply_cache WHERE cache_key IN (
                            SELECT cache_key FROM ai_reply_cache ORDER BY created_ts ASC LIMIT ?
                        )
                        """,
                        (excess,),
                    )
    except sqlite3.Error as e:
        _log.debug("[AI-CACHE] Lỗi ghi cache: %s", e)


def record_channel_token_usage(channel_id: int | str | None, est_tokens: int) -> None:
    """Cộng dồn số lần gọi và token ước lượng theo kênh/ngày."""
    if channel_id is None or str(channel_id).strip() in ("", "0"):
        return
    day = _today_str()
    cid = str(channel_id).strip()
    tok = max(0, int(est_tokens))
    try:
        with _DB_LOCK:
            with _connect() as conn:
                conn.execute(
                    """
                    INSERT INTO ai_channel_usage_daily (date_str, channel_id, calls, est_tokens)
                    VALUES (?, ?, 1, ?)
                    ON CONFLICT(date_str, channel_id) DO UPDATE SET
                        calls = calls + 1,
                        est_tokens = est_tokens + excluded.est_tokens
                    """,
                    (day, cid, tok),
                )
    except sqlite3.Error as e:
        _log.debug("[AI-QUOTA] Lỗi ghi usage kênh %s: %s", cid, e)


def check_channel_token_budget(
    channel_id: int | str | None,
    daily_limit: int | None = None,
) -> tuple[bool, int, int]:
    """Kiểm tra hạn mức token/ngày của kênh.

    Trả (allowed, used_tokens, limit_tokens). Nếu limit <= 0 nghĩa là không giới hạn.
    """
    lim = DEFAULT_DAILY_TOKEN_LIMIT_PER_CHANNEL if daily_limit is None else int(daily_limit)
    if channel_id is None or str(channel_id).strip() in ("", "0"):
        return (True, 0, lim)
    day = _today_str()
    cid = str(channel_id).strip()
    used = 0
    try:
        with _DB_LOCK:
            with _connect() as conn:
                row = conn.execute(
                    "SELECT est_tokens FROM ai_channel_usage_daily WHERE date_str = ? AND channel_id = ?",
                    (day, cid),
                ).fetchone()
                used = int(row["est_tokens"]) if row else 0
    except sqlite3.Error:
        return (True, 0, lim)
    if lim > 0 and used >= lim:
        return (False, used, lim)
    return (True, used, lim)
