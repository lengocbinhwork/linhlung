"""DDL schema và migration tách từ services/db_core.py để giữ init_db gọn (<100 dòng)."""
from __future__ import annotations

import sqlite3
from typing import Callable

CORE_TABLES_SQL = """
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

"""

GAME_ECONOMY_TABLES_SQL = """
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

MARKET_JOB_TABLES_SQL = """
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


def create_core_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(CORE_TABLES_SQL)


def create_game_economy_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(GAME_ECONOMY_TABLES_SQL)


def create_market_job_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(MARKET_JOB_TABLES_SQL)


def run_core_column_migrations(
    conn: sqlite3.Connection,
    get_column_exists: Callable[[sqlite3.Connection, str], set[str]],
) -> None:
    _column_exists = get_column_exists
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


def run_market_and_version_migrations(
    conn: sqlite3.Connection,
    schema_version: int,
    get_column_exists: Callable[[sqlite3.Connection, str], set[str]],
) -> None:
    _SCHEMA_VERSION = schema_version
    _column_exists = get_column_exists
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
    run_fts5_v13_migration(conn)
    run_ai_quota_v14_migration(conn)
    conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION};")
    conn.commit()


def run_fts5_v13_migration(conn: sqlite3.Connection) -> bool:
    """Migration v13 (idempotent): tạo bảng ảo FTS5 knowledge_fts cho tra cứu tiếng Việt."""
    try:
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
                source_type UNINDEXED,
                source_key UNINDEXED,
                category,
                title,
                content,
                title_ascii,
                content_ascii,
                tokenize='unicode61 remove_diacritics 2'
            );
            """
        )
        return True
    except sqlite3.OperationalError:
        return False

def run_ai_quota_v14_migration(conn: sqlite3.Connection) -> None:
    """Migration v14 (idempotent): bảng lưu cooldown API key, cache câu trả lời AI và quota kênh/ngày."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS api_key_cooldowns (
            key_fingerprint TEXT PRIMARY KEY,
            cooldown_until REAL NOT NULL DEFAULT 0.0,
            reason TEXT NOT NULL DEFAULT '',
            updated_ts REAL NOT NULL DEFAULT 0.0
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_channel_usage_daily (
            date_str TEXT NOT NULL,
            channel_id TEXT NOT NULL,
            calls INTEGER NOT NULL DEFAULT 0,
            est_tokens INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (date_str, channel_id)
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_reply_cache (
            cache_key TEXT PRIMARY KEY,
            char_key TEXT NOT NULL DEFAULT '',
            reply_text TEXT NOT NULL,
            expires_ts REAL NOT NULL,
            created_ts REAL NOT NULL
        );
        """
    )
