"""DDL schema và migration tách từ services/db_core.py để giữ init_db gọn (<100 dòng)."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Callable

from shared.currency import LEGACY_DB_KEY_MAP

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
                CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at
                    ON audit_logs(created_at);

                CREATE INDEX IF NOT EXISTS idx_knowledge_pinned_score
                    ON knowledge(pinned DESC, score DESC, id DESC);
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

                CREATE INDEX IF NOT EXISTS idx_economy_balance
                    ON economy_wallets(balance DESC);
                CREATE INDEX IF NOT EXISTS idx_activity_msg_count
                    ON member_activity(msg_count DESC);

                CREATE TABLE IF NOT EXISTS autochat_recent_topics (
                    topic TEXT PRIMARY KEY,
                    used_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS autochat_embedding_cache (
                    text_hash TEXT PRIMARY KEY,
                    vector_json TEXT NOT NULL,
                    model TEXT NOT NULL DEFAULT '',
                    created_ts REAL NOT NULL DEFAULT 0.0
                );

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
                    currency TEXT NOT NULL DEFAULT 'nganphieu',
                    created_ts REAL NOT NULL,
                    settled_ts REAL
                );
                CREATE INDEX IF NOT EXISTS idx_pending_bets_round
                    ON pending_bets(round_id);
                CREATE INDEX IF NOT EXISTS idx_pending_bets_user
                    ON pending_bets(discord_id);

                CREATE TABLE IF NOT EXISTS game_transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    discord_id TEXT NOT NULL,
                    tx_type TEXT NOT NULL,
                    amount INTEGER NOT NULL,
                    balance_after INTEGER NOT NULL DEFAULT 0,
                    currency TEXT NOT NULL DEFAULT 'nganphieu',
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
                CREATE INDEX IF NOT EXISTS idx_stock_holdings_symbol
                    ON stock_holdings(symbol);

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


ColumnExistsFn = Callable[[sqlite3.Connection, str, str], bool]


def _add_missing_columns(
    conn: sqlite3.Connection,
    column_exists: ColumnExistsFn,
    columns: tuple[tuple[str, str, str], ...],
) -> None:
    for tbl, col, typedef in columns:
        if not column_exists(conn, tbl, col):
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {typedef}")


# --- Migration đánh số phiên bản (idempotent, chạy theo thứ tự) ---
def _migration_v10_member_profile(conn: sqlite3.Connection, column_exists: ColumnExistsFn) -> None:
    _add_missing_columns(conn, column_exists, (("member_profiles", "ingame_name", "TEXT NOT NULL DEFAULT ''"),))
    conn.execute("CREATE INDEX IF NOT EXISTS idx_member_profiles_discord_id ON member_profiles(discord_id);")


def _migration_v10_member_activity(conn: sqlite3.Connection, column_exists: ColumnExistsFn) -> None:
    _add_missing_columns(
        conn,
        column_exists,
        (
            ("member_activity", "xp", "INTEGER NOT NULL DEFAULT 0"),
            ("member_activity", "level", "INTEGER NOT NULL DEFAULT 0"),
        ),
    )


def _migration_v11_economy_wallets(conn: sqlite3.Connection, column_exists: ColumnExistsFn) -> None:
    _add_missing_columns(
        conn,
        column_exists,
        (
            ("economy_wallets", "tickets", "INTEGER NOT NULL DEFAULT 0"),
            ("economy_wallets", "kct", "INTEGER NOT NULL DEFAULT 0"),
            ("economy_wallets", "orbs", "INTEGER NOT NULL DEFAULT 0"),
            ("economy_wallets", "rubies", "INTEGER NOT NULL DEFAULT 0"),
            ("economy_wallets", "title", "TEXT NOT NULL DEFAULT ''"),
            ("economy_wallets", "province", "TEXT NOT NULL DEFAULT ''"),
        ),
    )


def _migration_v12_jobs_and_stock(conn: sqlite3.Connection, column_exists: ColumnExistsFn) -> None:
    _add_missing_columns(
        conn,
        column_exists,
        (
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
        ),
    )


def _migration_v13_knowledge_fts(conn: sqlite3.Connection, column_exists: ColumnExistsFn) -> None:
    run_fts5_v13_migration(conn)


def _migration_v14_ai_quota(conn: sqlite3.Connection, column_exists: ColumnExistsFn) -> None:
    run_ai_quota_v14_migration(conn)


def _migration_v15_pending_bets_settled_ts(conn: sqlite3.Connection, column_exists: ColumnExistsFn) -> None:
    if not column_exists(conn, "pending_bets", "settled_ts"):
        conn.execute("ALTER TABLE pending_bets ADD COLUMN settled_ts REAL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pending_bets_unsettled ON pending_bets(created_ts) WHERE settled_ts IS NULL")


def _migration_v16_game_transactions_currency(conn: sqlite3.Connection, column_exists: ColumnExistsFn) -> None:
    _add_missing_columns(
        conn,
        column_exists,
        (("game_transactions", "currency", "TEXT NOT NULL DEFAULT 'nganphieu'"),),
    )


CORE_MIGRATIONS: tuple[tuple[str, Callable[[sqlite3.Connection, ColumnExistsFn], None]], ...] = (
    ("v10.member_profile", _migration_v10_member_profile),
    ("v10.member_activity", _migration_v10_member_activity),
    ("v11.economy_wallets", _migration_v11_economy_wallets),
)

MARKET_MIGRATIONS: tuple[tuple[str, Callable[[sqlite3.Connection, ColumnExistsFn], None]], ...] = (
    ("v12.jobs_and_stock", _migration_v12_jobs_and_stock),
    ("v13.knowledge_fts", _migration_v13_knowledge_fts),
    ("v14.ai_quota", _migration_v14_ai_quota),
    ("v15.pending_bets_settled_ts", _migration_v15_pending_bets_settled_ts),
    ("v16.game_transactions_currency", _migration_v16_game_transactions_currency),
)


def run_core_column_migrations(conn: sqlite3.Connection, get_column_exists: ColumnExistsFn) -> None:
    for name, migrate in CORE_MIGRATIONS:
        try:
            migrate(conn, get_column_exists)
        except sqlite3.Error as exc:
            raise RuntimeError(f"Migration lõi {name} thất bại: {exc}") from exc


def run_market_and_version_migrations(
    conn: sqlite3.Connection,
    schema_version: int,
    get_column_exists: ColumnExistsFn,
    *,
    bump_version: bool = True,
) -> None:
    """Chạy migration đánh số v12–v14. ``bump_version=False`` để caller tự bump sau data migration."""
    for name, migrate in MARKET_MIGRATIONS:
        try:
            migrate(conn, get_column_exists)
        except sqlite3.Error as exc:
            raise RuntimeError(f"Migration {name} thất bại: {exc}") from exc
    if bump_version:
        conn.execute(f"PRAGMA user_version = {schema_version};")
    conn.commit()


def run_fts5_v13_migration(conn: sqlite3.Connection) -> bool:
    """Migration v13 (idempotent): tạo bảng ảo FTS5 knowledge_fts cho tra cứu tiếng Việt.

    DDL + bước nâng shape (``title``/``content`` -> UNINDEXED) nằm duy nhất ở
    ``services.fts_search``; import trễ để giữ db_schema không phụ thuộc vòng lặp.
    """
    from services.fts_search import ensure_fts5_table

    return ensure_fts5_table(conn)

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
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_ai_reply_cache_expires
            ON ai_reply_cache(expires_ts);
        """
    )


# ==============================================================================
# Data migrations có đánh số phiên bản (bảng schema_migrations)
# ------------------------------------------------------------------------------
# Tách khỏi ``PRAGMA user_version`` (giữ v14 để tương thích bản cũ): mỗi lần chỉ
# chạy đúng một lần, nhờ vậy có thể thêm bước sửa DỮ LIỆU mà không lặp lại.
# ==============================================================================
def _migrate_currency_keys_v1(conn: sqlite3.Connection) -> int:
    """Chuyển giá trị tiền tệ cũ (xu/ticket/orbs/ruby/kct) sang key Nghịch Thủy Hàn.

    Thứ tự quan trọng: ``xu`` (cột balance) phải đổi trước ``ticket`` -> ``xu``
    để không ghi đè chéo.
    """
    updated = 0
    for old_key, new_key in LEGACY_DB_KEY_MAP.items():
        cur = conn.execute("UPDATE pending_bets SET currency = ? WHERE currency = ?", (new_key, old_key))
        updated += int(cur.rowcount or 0)
    return updated


def _migrate_index_and_legacy_data_v2(conn: sqlite3.Connection) -> int:
    """Dọn chỉ mục thừa + chuẩn hóa dữ liệu cũ (idempotent, chạy đúng 1 lần).

    1. Xóa 2 chỉ mục dư trên ``INTEGER PRIMARY KEY`` (ROWID đã là khóa tra cứu).
    2. Xóa túi đồ đã về 0 (``qty <= 0``) — các dòng này không còn giá trị sử dụng.
    3. Chuẩn hóa ``game_rounds.created_at`` dạng ``DD/MM/YYYY HH:MM:SS`` sang ISO
       ``YYYY-MM-DD HH:MM:SS`` để ``ORDER BY created_at`` trên chỉ mục sắp đúng thời gian.
    """
    changed = 0
    for idx_name in ("idx_short_memory_id", "idx_audit_logs_id"):
        conn.execute(f"DROP INDEX IF EXISTS {idx_name}")

    cur = conn.execute("DELETE FROM user_inventory WHERE qty <= 0")
    changed += int(cur.rowcount or 0)

    # Chỉ khớp chuỗi đúng 19 ký tự DD/MM/YYYY HH:MM:SS và ngày hợp lệ; ISO không khớp GLOB.
    cur = conn.execute(
        """
        UPDATE game_rounds
        SET created_at = substr(created_at, 7, 4) || '-' || substr(created_at, 4, 2) || '-'
            || substr(created_at, 1, 2) || substr(created_at, 11)
        WHERE created_at GLOB '[0-3][0-9]/[0-1][0-9]/[0-9][0-9][0-9][0-9] [0-9][0-9]:[0-9][0-9]:[0-9][0-9]'
          AND date(substr(created_at, 7, 4) || '-' || substr(created_at, 4, 2) || '-' || substr(created_at, 1, 2))
              IS NOT NULL
        """
    )
    changed += int(cur.rowcount or 0)
    return changed


DATA_MIGRATIONS: list[tuple[int, str, Callable[[sqlite3.Connection], int]]] = [
    (1, "currency_keys_v17_v61", _migrate_currency_keys_v1),
    (2, "index_and_legacy_data_cleanup_v17_v64", _migrate_index_and_legacy_data_v2),
]


def ensure_migration_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )


def run_data_migrations(conn: sqlite3.Connection) -> list[int]:
    """Áp các data migration còn thiếu; trả danh sách version vừa chạy."""
    ensure_migration_table(conn)
    applied = {int(r[0]) for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    done: list[int] = []
    for version, name, fn in DATA_MIGRATIONS:
        if version in applied:
            continue
        fn(conn)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT OR REPLACE INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
            (version, name, stamp),
        )
        done.append(version)
    return done
