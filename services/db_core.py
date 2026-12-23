from core.logger_setup import get_logger
_log = get_logger("db_core")

import time
import contextlib
import os
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from core.config import DB_PATH

_DB_LOCK = threading.RLock()
_SCHEMA_VERSION = 12
_VN_TZ = timezone(timedelta(hours=7))


@contextlib.contextmanager
def _connect():
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15.0, check_same_thread=False)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA cache_size=-2000;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


_ALLOWED_SCHEMA_TABLES = frozenset({
    "knowledge", "member_profiles", "short_memory", "character_thoughts",
    "audit_logs", "economy_wallets", "member_activity", "user_inventory",
    "bank_accounts", "api_usage_daily", "user_game_prefs", "game_stats",
    "game_rounds", "game_transactions", "game_quests_daily", "game_cooldowns",
    "event_claims", "member_collections", "stock_market", "stock_price_history",
    "stock_holdings", "user_jobs", "job_activity_logs", "user_titles", "red_envelopes", "pending_bets",
})


def _column_exists(conn: sqlite3.Connection, table_name: str, column_name: str) -> bool:
    tname = str(table_name)
    if tname not in _ALLOWED_SCHEMA_TABLES or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", tname):
        raise ValueError(f"Tên bảng không hợp lệ hoặc ngoài allowlist: {table_name!r}")
    rows = conn.execute(f"PRAGMA table_info({tname});").fetchall()
    return any(str(r["name"]).lower() == column_name.lower() for r in rows)


def init_db(on_after_init=None) -> None:
    with _DB_LOCK:
        with _connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS knowledge (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT 'chung',
                    subject TEXT NOT NULL DEFAULT '',
                    fact TEXT NOT NULL UNIQUE,
                    source TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    score INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS member_profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    canonical_name TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL DEFAULT '',
                    discord_id TEXT NOT NULL DEFAULT '',
                    roles TEXT NOT NULL DEFAULT '',
                    sect TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    ingame_name TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS short_memory (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    speaker TEXT NOT NULL,
                    text TEXT NOT NULL,
                    time_str TEXT NOT NULL DEFAULT '',
                    log_tag TEXT NOT NULL DEFAULT 'CHAT',
                    created_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS character_thoughts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    char_key TEXT NOT NULL,
                    mood TEXT NOT NULL DEFAULT '',
                    thought TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_id TEXT NOT NULL DEFAULT '',
                    actor_name TEXT NOT NULL DEFAULT '',
                    channel_id TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_knowledge_pinned_score
                    ON knowledge(pinned DESC, score DESC, id DESC);
                CREATE INDEX IF NOT EXISTS idx_short_memory_id
                    ON short_memory(id DESC);
                CREATE INDEX IF NOT EXISTS idx_character_thoughts_char_id
                    ON character_thoughts(char_key, id DESC);
                CREATE TABLE IF NOT EXISTS economy_wallets (
                    discord_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL DEFAULT '',
                    balance INTEGER NOT NULL DEFAULT 100,
                    last_daily_date TEXT NOT NULL DEFAULT '',
                    streak INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS member_activity (
                    discord_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL DEFAULT '',
                    msg_count INTEGER NOT NULL DEFAULT 0,
                    xp INTEGER NOT NULL DEFAULT 0,
                    level INTEGER NOT NULL DEFAULT 0,
                    current_tier INTEGER NOT NULL DEFAULT 0,
                    last_counted_ts REAL NOT NULL DEFAULT 0.0,
                    updated_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS user_inventory (
                    discord_id TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    qty INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (discord_id, item_id)
                );

                CREATE INDEX IF NOT EXISTS idx_audit_logs_id
                    ON audit_logs(id DESC);
                CREATE INDEX IF NOT EXISTS idx_economy_balance
                    ON economy_wallets(balance DESC);
                CREATE INDEX IF NOT EXISTS idx_activity_msg_count
                    ON member_activity(msg_count DESC);

                CREATE TABLE IF NOT EXISTS bank_accounts (
                    discord_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL DEFAULT '',
                    deposit_balance INTEGER NOT NULL DEFAULT 0,
                    loan_balance INTEGER NOT NULL DEFAULT 0,
                    total_interest_earned INTEGER NOT NULL DEFAULT 0,
                    last_interest_ts REAL NOT NULL DEFAULT 0.0,
                    opened_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS api_usage_daily (
                    date_str TEXT NOT NULL,
                    task_type TEXT NOT NULL DEFAULT 'reply',
                    calls INTEGER NOT NULL DEFAULT 0,
                    ok_calls INTEGER NOT NULL DEFAULT 0,
                    err_429 INTEGER NOT NULL DEFAULT 0,
                    err_auth INTEGER NOT NULL DEFAULT 0,
                    input_chars INTEGER NOT NULL DEFAULT 0,
                    output_chars INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (date_str, task_type)
                );

                CREATE TABLE IF NOT EXISTS user_game_prefs (
                    discord_id TEXT PRIMARY KEY,
                    quick_bet_amount INTEGER NOT NULL DEFAULT 50,
                    presets_json TEXT NOT NULL DEFAULT '[50, 100, 250, 500, 1000]',
                    all_games_enabled INTEGER NOT NULL DEFAULT 1,
                    taixiu_enabled INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS game_stats (
                    discord_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL DEFAULT '',
                    fish_count INTEGER NOT NULL DEFAULT 0,
                    mine_count INTEGER NOT NULL DEFAULT 0,
                    hunt_count INTEGER NOT NULL DEFAULT 0,
                    chop_count INTEGER NOT NULL DEFAULT 0,
                    smelt_count INTEGER NOT NULL DEFAULT 0,
                    taixiu_wins INTEGER NOT NULL DEFAULT 0,
                    taixiu_losses INTEGER NOT NULL DEFAULT 0,
                    total_won INTEGER NOT NULL DEFAULT 0,
                    total_lost INTEGER NOT NULL DEFAULT 0,
                    tickets INTEGER NOT NULL DEFAULT 0,
                    bio TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS game_rounds (
                    round_id TEXT PRIMARY KEY,
                    game_type TEXT NOT NULL DEFAULT 'taixiu',
                    channel_id TEXT NOT NULL DEFAULT '',
                    result_summary TEXT NOT NULL DEFAULT '',
                    dice_json TEXT NOT NULL DEFAULT '[]',
                    total INTEGER NOT NULL DEFAULT 0,
                    bets_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_game_rounds_created_at
                    ON game_rounds(created_at DESC);

                CREATE TABLE IF NOT EXISTS pending_bets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    round_id TEXT NOT NULL,
                    game_type TEXT NOT NULL,
                    discord_id TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    amount INTEGER NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'xu',
                    created_ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pending_bets_round
                    ON pending_bets(round_id);

                CREATE TABLE IF NOT EXISTS game_transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    discord_id TEXT NOT NULL,
                    tx_type TEXT NOT NULL,
                    amount INTEGER NOT NULL,
                    balance_after INTEGER NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_game_tx_user_id
                    ON game_transactions(discord_id, id DESC);

                CREATE TABLE IF NOT EXISTS game_quests_daily (
                    discord_id TEXT NOT NULL,
                    date_str TEXT NOT NULL,
                    fish_done INTEGER NOT NULL DEFAULT 0,
                    mine_done INTEGER NOT NULL DEFAULT 0,
                    hunt_done INTEGER NOT NULL DEFAULT 0,
                    chop_done INTEGER NOT NULL DEFAULT 0,
                    bet_done INTEGER NOT NULL DEFAULT 0,
                    claimed INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (discord_id, date_str)
                );

                CREATE TABLE IF NOT EXISTS game_cooldowns (
                    discord_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    ready_ts REAL NOT NULL,
                    PRIMARY KEY (discord_id, action)
                );

                CREATE TABLE IF NOT EXISTS event_claims (
                    discord_id TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    reward_coins INTEGER NOT NULL DEFAULT 0,
                    claimed_at TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (discord_id, event_id)
                );

                CREATE TABLE IF NOT EXISTS member_collections (
                    discord_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    first_found_at TEXT NOT NULL DEFAULT '',
                    found_count INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (discord_id, item_id)
                );
                CREATE INDEX IF NOT EXISTS idx_member_collections_user_cat
                    ON member_collections(discord_id, category);
                """
            )
            if not _column_exists(conn, "member_profiles", "ingame_name"):
                conn.execute("ALTER TABLE member_profiles ADD COLUMN ingame_name TEXT NOT NULL DEFAULT ''")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_member_profiles_discord_id ON member_profiles(discord_id);")
            if not _column_exists(conn, "member_activity", "xp"):
                conn.execute("ALTER TABLE member_activity ADD COLUMN xp INTEGER NOT NULL DEFAULT 0")
            if not _column_exists(conn, "member_activity", "level"):
                conn.execute("ALTER TABLE member_activity ADD COLUMN level INTEGER NOT NULL DEFAULT 0")
            # --- Economy Plus (v10): Multi-currency, Jobs, Stocks, Titles, Red Envelopes ---
            for col_sql in (
                ("economy_wallets", "tickets", "INTEGER NOT NULL DEFAULT 0"),
                ("economy_wallets", "kct", "INTEGER NOT NULL DEFAULT 0"),
                ("economy_wallets", "orbs", "INTEGER NOT NULL DEFAULT 0"),
                ("economy_wallets", "rubies", "INTEGER NOT NULL DEFAULT 0"),
                ("economy_wallets", "title", "TEXT NOT NULL DEFAULT ''"),
                ("economy_wallets", "province", "TEXT NOT NULL DEFAULT ''"),
            ):
                tbl, col, typedef = col_sql
                if not _column_exists(conn, tbl, col):
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {typedef}")

            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS stock_market (
                    symbol TEXT PRIMARY KEY,
                    name TEXT NOT NULL DEFAULT '',
                    sector TEXT NOT NULL DEFAULT '',
                    price INTEGER NOT NULL DEFAULT 100,
                    prev_price INTEGER NOT NULL DEFAULT 100,
                    updated_ts REAL NOT NULL DEFAULT 0.0
                );

                CREATE TABLE IF NOT EXISTS stock_price_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    ts REAL NOT NULL,
                    price REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_stock_hist ON stock_price_history (symbol, timeframe, ts);

                CREATE TABLE IF NOT EXISTS stock_holdings (
                    discord_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    qty INTEGER NOT NULL DEFAULT 0,
                    avg_cost REAL NOT NULL DEFAULT 0.0,
                    PRIMARY KEY (discord_id, symbol)
                );

                CREATE TABLE IF NOT EXISTS user_jobs (
                    discord_id TEXT PRIMARY KEY,
                    company TEXT NOT NULL DEFAULT '',
                    position_idx INTEGER NOT NULL DEFAULT 0,
                    shifts INTEGER NOT NULL DEFAULT 0,
                    xp INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS job_activity_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    discord_id TEXT NOT NULL,
                    company TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL DEFAULT '',
                    orbs_delta REAL NOT NULL DEFAULT 0.0,
                    salary_delta REAL NOT NULL DEFAULT 0.0,
                    note TEXT NOT NULL DEFAULT '',
                    created_ts REAL NOT NULL DEFAULT 0.0
                );
                CREATE INDEX IF NOT EXISTS idx_job_logs_user_ts
                    ON job_activity_logs(discord_id, created_ts);

                CREATE TABLE IF NOT EXISTS user_titles (
                    discord_id TEXT NOT NULL,
                    title_id TEXT NOT NULL,
                    unlocked_at TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (discord_id, title_id)
                );

                CREATE TABLE IF NOT EXISTS red_envelopes (
                    envelope_id TEXT PRIMARY KEY,
                    creator_id TEXT NOT NULL,
                    creator_name TEXT NOT NULL DEFAULT '',
                    total_amount INTEGER NOT NULL,
                    remaining_amount INTEGER NOT NULL,
                    remaining_slots INTEGER NOT NULL,
                    claims_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL DEFAULT ''
                );
                """
            )
            for col_sql in (
                ("user_jobs", "contract_days", "INTEGER NOT NULL DEFAULT 10"),
                ("user_jobs", "penalty_orbs", "INTEGER NOT NULL DEFAULT 300"),
                ("user_jobs", "joined_ts", "REAL NOT NULL DEFAULT 0.0"),
                ("user_jobs", "left_ts", "REAL NOT NULL DEFAULT 0.0"),
                ("user_jobs", "last_company", "TEXT NOT NULL DEFAULT ''"),
                ("user_jobs", "weekly_orbs", "INTEGER NOT NULL DEFAULT 0"),
                ("user_jobs", "status", "TEXT NOT NULL DEFAULT 'probation'"),
                ("user_jobs", "total_orbs", "REAL NOT NULL DEFAULT 0.0"),
                ("user_jobs", "probation_orbs", "REAL NOT NULL DEFAULT 0.0"),
                ("user_jobs", "total_salary_orbs", "REAL NOT NULL DEFAULT 0.0"),
                ("user_jobs", "unpaid_salary_orbs", "REAL NOT NULL DEFAULT 0.0"),
                ("user_jobs", "week_key", "TEXT NOT NULL DEFAULT ''"),
                ("stock_market", "total_shares", "INTEGER NOT NULL DEFAULT 4000"),
                ("stock_market", "sold_shares", "INTEGER NOT NULL DEFAULT 0"),
                ("stock_market", "bankrupt", "INTEGER NOT NULL DEFAULT 0"),
                ("stock_market", "short_desc", "TEXT NOT NULL DEFAULT ''"),
                ("stock_market", "emoji", "TEXT NOT NULL DEFAULT '📈'"),
            ):
                tbl, col, typedef = col_sql
                if not _column_exists(conn, tbl, col):
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {typedef}")
            conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION};")
            conn.commit()
    if on_after_init is not None:
        on_after_init()


def log_admin_audit(actor_id: str, actor_name: str, channel_id: str, action: str, details: str = "") -> None:
    now_iso = datetime.now(_VN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    with _DB_LOCK:
        try:
            with _connect() as conn:
                conn.execute(
                    """
                    INSERT INTO audit_logs (actor_id, actor_name, channel_id, action, details, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (str(actor_id), str(actor_name)[:100], str(channel_id), str(action)[:60], str(details)[:500], now_iso),
                )
        except Exception as e:
            _log.info("%s", f'[AUDIT] Không ghi được audit_logs: {e}')


def get_pragma_status() -> dict[str, Any]:
    with _DB_LOCK:
        with _connect() as conn:
            return {
                "journal_mode": conn.execute("PRAGMA journal_mode;").fetchone()[0],
                "cache_size": conn.execute("PRAGMA cache_size;").fetchone()[0],
                "synchronous": conn.execute("PRAGMA synchronous;").fetchone()[0],
                "temp_store": conn.execute("PRAGMA temp_store;").fetchone()[0],
                "user_version": conn.execute("PRAGMA user_version;").fetchone()[0],
            }


def run_wal_checkpoint(mode: str = "PASSIVE") -> tuple[int, int, int]:
    """Chạy bảo trì SQLite WAL checkpoint an toàn (allowlist chế độ)."""
    allowed_modes = {"PASSIVE", "FULL", "RESTART", "TRUNCATE"}
    m = str(mode or "PASSIVE").strip().upper()
    if m not in allowed_modes:
        raise ValueError(f"Chế độ WAL checkpoint không hợp lệ: {mode!r}")
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute(f"PRAGMA wal_checkpoint({m});").fetchone()
            return (int(row[0]), int(row[1]), int(row[2])) if row else (0, 0, 0)


def create_db_backup(dest_path: str) -> bool:
    tmp_path = f"{dest_path}.tmp"
    with _DB_LOCK:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            with _connect() as src:
                with contextlib.closing(sqlite3.connect(tmp_path)) as dst:
                    src.backup(dst)
            os.replace(tmp_path, dest_path)
            return os.path.exists(dest_path)
        except Exception as e:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            _log.warning("[SQLITE-BACKUP] Lỗi backup DB: %s", e)
            return False


def record_api_usage(
    task_type: str = "reply",
    ok: bool = False,
    err_429: bool = False,
    err_auth: bool = False,
    input_chars: int = 0,
    output_chars: int = 0,
) -> None:
    """Ghi nhận nhẹ lượt gọi Gemini theo ngày (không bao giờ ném lỗi ra luồng chính)."""
    day = datetime.now(_VN_TZ).strftime("%Y-%m-%d")
    with _DB_LOCK:
        try:
            with _connect() as conn:
                conn.execute(
                    """
                    INSERT INTO api_usage_daily (date_str, task_type, calls, ok_calls, err_429, err_auth, input_chars, output_chars)
                    VALUES (?, ?, 1, ?, ?, ?, ?, ?)
                    ON CONFLICT(date_str, task_type) DO UPDATE SET
                        calls = calls + 1,
                        ok_calls = ok_calls + excluded.ok_calls,
                        err_429 = err_429 + excluded.err_429,
                        err_auth = err_auth + excluded.err_auth,
                        input_chars = input_chars + excluded.input_chars,
                        output_chars = output_chars + excluded.output_chars
                    """,
                    (
                        day,
                        str(task_type)[:40],
                        1 if ok else 0,
                        1 if err_429 else 0,
                        1 if err_auth else 0,
                        max(0, int(input_chars)),
                        max(0, int(output_chars)),
                    ),
                )
        except Exception as e:
            _log.info("%s", f'[USAGE] Không ghi được api_usage_daily: {e}')


def get_api_usage_summary(days: int = 7) -> list[dict[str, Any]]:
    """Lấy thống kê lượt gọi Gemini trong N ngày gần nhất."""
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute(
                """
                SELECT date_str, SUM(calls) AS calls, SUM(ok_calls) AS ok_calls,
                       SUM(err_429) AS err_429, SUM(err_auth) AS err_auth,
                       SUM(input_chars) AS input_chars, SUM(output_chars) AS output_chars
                FROM api_usage_daily
                GROUP BY date_str
                ORDER BY date_str DESC
                LIMIT ?
                """,
                (max(1, int(days)),),
            ).fetchall()
            return [dict(r) for r in rows]


def record_pending_bet(
    round_id: str,
    game_type: str,
    discord_id: str,
    amount: int,
    display_name: str = "",
    currency: str = "xu",
) -> None:
    """Lưu cược dở dang vào SQLite để tự hoàn tiền nếu bot crash/restart."""
    amt = int(amount)
    if amt <= 0 or not round_id:
        return
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO pending_bets (round_id, game_type, discord_id, display_name, amount, currency, created_ts) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (str(round_id), str(game_type)[:32], str(discord_id), str(display_name)[:80], amt, str(currency)[:16], time.time()),
            )


def clear_pending_round(round_id: str) -> int:
    """Xóa toàn bộ pending_bets của một phiên sau khi đã trả thưởng/kết thúc."""
    if not round_id:
        return 0
    with _DB_LOCK:
        with _connect() as conn:
            cur = conn.execute("DELETE FROM pending_bets WHERE round_id = ?", (str(round_id),))
            return int(cur.rowcount or 0)


def refund_stale_pending_bets(max_age_sec: float = 120.0) -> list[dict[str, Any]]:
    """Tự động hoàn xu nguyên tử cho các cược dở dang quá hạn (sau restart/crash)."""
    cutoff = time.time() - max(0.0, float(max_age_sec))
    refunded: list[dict[str, Any]] = []
    now_iso = datetime.now(_VN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT id, round_id, game_type, discord_id, display_name, amount, currency "
                "FROM pending_bets WHERE created_ts <= ? ORDER BY id ASC",
                (cutoff,),
            ).fetchall()
            for r in rows:
                uid = str(r["discord_id"])
                amt = int(r["amount"])
                rid = str(r["round_id"])
                gtype = str(r["game_type"])
                dname = str(r["display_name"] or uid)
                curr = str(r["currency"] or "").strip().lower()
                if amt > 0 and curr in ("xu", "kct"):
                    col = "balance" if curr == "xu" else "kct"
                    curr_label = "Xu" if curr == "xu" else "KCT"
                    conn.execute(
                        "INSERT OR IGNORE INTO economy_wallets (discord_id, display_name, balance, kct, last_daily_date, streak, updated_at) "
                        "VALUES (?, ?, 0, 0, '', 0, ?)",
                        (uid, dname, now_iso),
                    )
                    conn.execute(
                        f"UPDATE economy_wallets SET {col} = {col} + ?, updated_at = ? WHERE discord_id = ?",
                        (amt, now_iso, uid),
                    )
                    bal_row = conn.execute(f"SELECT {col} FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                    bal_after = int(bal_row[col]) if bal_row else amt
                    conn.execute(
                        "INSERT INTO game_transactions (discord_id, tx_type, amount, balance_after, note, created_at) "
                        "VALUES (?, 'refund', ?, ?, ?, ?)",
                        (uid, amt, bal_after, f"Hoàn cược tự động ({curr_label}) phiên gián đoạn {gtype} ({rid})", now_iso),
                    )
                    refunded.append({"round_id": rid, "game_type": gtype, "discord_id": uid, "amount": amt, "currency": curr})
                    conn.execute("DELETE FROM pending_bets WHERE id = ?", (int(r["id"]),))
                else:
                    _log.warning(
                        "[PENDING-REFUND] Bỏ qua xóa pending_bet id=%s round=%s currency=%r amount=%s (chưa hỗ trợ hoàn tự động)",
                        r["id"], rid, r["currency"], amt,
                    )
    return refunded
