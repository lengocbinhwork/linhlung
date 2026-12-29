from shared.logger_setup import get_logger
_log = get_logger("db_core")

import atexit
import contextlib
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from shared.config import BACKUP_DIR, DB_PATH
from shared.currency import CURRENCY_COLUMNS, CURRENCY_LABELS, normalize_key

_DB_LOCK = threading.RLock()
_SCHEMA_VERSION = 16
_VN_TZ = timezone(timedelta(hours=7))

# Thread-local SQLite connection pool: mở kết nối và chạy PRAGMA 1 lần duy nhất cho mỗi (thread, db_path).
_POOL_LOCK = threading.Lock()
_THREAD_LOCAL = threading.local()
_ALL_POOLED_CONNS: list[tuple[sqlite3.Connection, str]] = []
_POOL_STATS: dict[str, int] = {
    "connections_opened": 0,
    "pragma_init_count": 0,
    "reuse_hits": 0,
}


def _file_identity(abs_path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(abs_path)
        return (st.st_dev, st.st_ino)
    except OSError:
        return None


def _get_thread_pool() -> tuple[dict[str, tuple[sqlite3.Connection, tuple[int, int] | None]], dict[str, int]]:
    conns = getattr(_THREAD_LOCAL, "conns", None)
    depths = getattr(_THREAD_LOCAL, "depths", None)
    if conns is None:
        conns = {}
        _THREAD_LOCAL.conns = conns
    if depths is None:
        depths = {}
        _THREAD_LOCAL.depths = depths
    return conns, depths


def _open_configured_connection(abs_path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    conn = sqlite3.connect(abs_path, timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA cache_size=-2000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA busy_timeout=15000;")
    with _POOL_LOCK:
        _POOL_STATS["connections_opened"] += 1
        _POOL_STATS["pragma_init_count"] += 1
        _ALL_POOLED_CONNS.append((conn, abs_path))
    return conn


def _discard_conn(conn: sqlite3.Connection) -> None:
    try:
        conn.close()
    except sqlite3.Error:
        _log.debug("Bỏ qua connection hỏng khi trả pool (close lỗi)", exc_info=True)
    with _POOL_LOCK:
        _ALL_POOLED_CONNS[:] = [(c, path) for (c, path) in _ALL_POOLED_CONNS if c is not conn]


def _get_pooled_connection(abs_path: str) -> sqlite3.Connection:
    conns, depths = _get_thread_pool()
    entry = conns.get(abs_path)
    if entry is not None:
        conn, cached_fid = entry
        current_fid = _file_identity(abs_path)
        valid = current_fid is not None and current_fid == cached_fid
        if valid:
            try:
                conn.total_changes  # kiểm tra kết nối còn mở
                with _POOL_LOCK:
                    _POOL_STATS["reuse_hits"] += 1
                return conn
            except sqlite3.ProgrammingError:
                valid = False
        if depths.get(abs_path, 0) == 0:
            conns.pop(abs_path, None)
            _discard_conn(conn)
    conn = _open_configured_connection(abs_path)
    conns[abs_path] = (conn, _file_identity(abs_path))
    return conn


def close_thread_connections() -> int:
    """Đóng toàn bộ kết nối SQLite đang cache của thread hiện tại."""
    conns, depths = _get_thread_pool()
    closed = 0
    for abs_path in list(conns.keys()):
        conn, _ = conns.pop(abs_path)
        depths.pop(abs_path, None)
        _discard_conn(conn)
        closed += 1
    return closed


def close_all_connections() -> int:
    """Đóng toàn bộ kết nối SQLite trong pool trên mọi thread (an toàn khi tắt bot)."""
    with _POOL_LOCK:
        items = list(_ALL_POOLED_CONNS)
        _ALL_POOLED_CONNS.clear()
    closed = 0
    for conn, _ in items:
        try:
            conn.close()
            closed += 1
        except sqlite3.Error:
            _log.debug("Đóng connection trong pool thất bại (bỏ qua)", exc_info=True)
    conns, depths = _get_thread_pool()
    conns.clear()
    depths.clear()
    return closed


def get_pool_stats() -> dict[str, int]:
    """Trả về thống kê tái sử dụng kết nối SQLite."""
    with _POOL_LOCK:
        return {
            "open_connections": len(_ALL_POOLED_CONNS),
            "connections_opened": _POOL_STATS["connections_opened"],
            "pragma_init_count": _POOL_STATS["pragma_init_count"],
            "reuse_hits": _POOL_STATS["reuse_hits"],
        }


atexit.register(close_all_connections)


@contextlib.contextmanager
def _connect():
    abs_path = os.path.abspath(DB_PATH)
    conn = _get_pooled_connection(abs_path)
    _, depths = _get_thread_pool()
    depth = depths.get(abs_path, 0)
    depths[abs_path] = depth + 1
    try:
        yield conn
        if depth == 0:
            conn.commit()
    except Exception:
        if depth == 0:
            try:
                conn.rollback()
            except sqlite3.Error:
                _log.debug("Rollback thất bại (connection có thể đã đóng)", exc_info=True)
        raise
    finally:
        new_depth = depths.get(abs_path, 1) - 1
        if new_depth <= 0:
            depths.pop(abs_path, None)
        else:
            depths[abs_path] = new_depth


_ALLOWED_SCHEMA_TABLES = frozenset({
    "knowledge", "member_profiles", "short_memory", "character_thoughts",
    "audit_logs", "economy_wallets", "member_activity", "user_inventory",
    "bank_accounts", "api_usage_daily", "user_game_prefs", "game_stats",
    "game_rounds", "game_transactions", "game_quests_daily", "game_cooldowns",
    "event_claims", "member_collections", "stock_market", "stock_price_history",
    "stock_holdings", "user_jobs", "job_activity_logs", "user_titles", "red_envelopes", "pending_bets",
    "api_key_cooldowns", "ai_channel_usage_daily", "ai_reply_cache", "schema_migrations",
    "autochat_recent_topics", "autochat_embedding_cache",
})


def _column_exists(conn: sqlite3.Connection, table_name: str, column_name: str) -> bool:
    tname = str(table_name)
    if tname not in _ALLOWED_SCHEMA_TABLES or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", tname):
        raise ValueError(f"Tên bảng không hợp lệ hoặc ngoài allowlist: {table_name!r}")
    rows = conn.execute(f"PRAGMA table_info({tname});").fetchall()
    return any(str(r["name"]).lower() == column_name.lower() for r in rows)


def verify_db_integrity(path: str) -> bool:
    """Chạy PRAGMA integrity_check trên bản backup; False nếu mở/đọc lỗi hoặc có trang hỏng."""
    try:
        uri = f"file:{os.path.abspath(path)}?mode=ro"
        with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
            row = conn.execute("PRAGMA integrity_check;").fetchone()
            return bool(row and str(row[0]).lower() == "ok")
    except sqlite3.Error:
        _log.error("[MIGRATE] Không kiểm tra được toàn vẹn bản backup: %s", path, exc_info=True)
        return False


def _pending_data_migration_versions(conn: sqlite3.Connection) -> list[int]:
    """Các data migration (bảng schema_migrations) chưa chạy trên DB hiện tại."""
    from services.db_schema import DATA_MIGRATIONS

    try:
        applied = {int(r[0]) for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    except sqlite3.Error:
        applied = set()
    return [version for version, _name, _fn in DATA_MIGRATIONS if version not in applied]


def init_db(on_after_init=None) -> None:
    from services.db_schema import (
        create_core_tables,
        create_game_economy_tables,
        create_market_job_tables,
        run_core_column_migrations,
        run_data_migrations,
        run_market_and_version_migrations,
    )
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    with _DB_LOCK:
        # Snapshot trước mọi thay đổi schema: DB legacy (user_version=0 nhưng có bảng),
        # DB cũ hơn, cả DB mới hơn (hạ cấp = rủi ro cao), và DB đã đúng version nhưng còn
        # data migration mới chưa chạy (data migration có thể xóa/sửa dữ liệu thật).
        if os.path.isfile(DB_PATH) and os.path.getsize(DB_PATH) > 0:
            try:
                with _connect() as pre_conn:
                    cur_ver = int(pre_conn.execute("PRAGMA user_version;").fetchone()[0])
                    has_tables = bool(
                        pre_conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1;").fetchone()
                    )
                    pending_data_migrations = _pending_data_migration_versions(pre_conn)
            except sqlite3.Error:
                cur_ver, has_tables, pending_data_migrations = 0, True, []
            if has_tables and cur_ver > _SCHEMA_VERSION:
                # Hạ cấp binary trên DB mới hơn: KHÔNG được ghi đè user_version, nếu không
                # lần chạy lại của bản mới sẽ bỏ qua migration v15+ và chết vì thiếu cột.
                raise RuntimeError(
                    f"[MIGRATE] DB đang ở schema v{cur_ver}, mới hơn bản chạy hiện tại (v{_SCHEMA_VERSION}). "
                    "Dừng lại để tránh hạ cấp lược đồ; hãy dùng đúng phiên bản code hoặc phục hồi snapshot."
                )
            if has_tables and (cur_ver != _SCHEMA_VERSION or pending_data_migrations):
                stamp = datetime.now(_VN_TZ).strftime("%Y%m%d_%H%M%S")
                tag = f"_dm{''.join(str(v) for v in pending_data_migrations)}" if pending_data_migrations else ""
                pre_backup = os.path.join(BACKUP_DIR, f"pre_v{_SCHEMA_VERSION}{tag}_{stamp}.db")
                if not create_db_backup(pre_backup):
                    # Dọn tệp snapshot dở/hỏng để không để lại rác trong backups/.
                    try:
                        os.remove(pre_backup)
                    except OSError:
                        _log.debug("Không xóa được snapshot lỗi: %s", pre_backup, exc_info=True)
                    raise RuntimeError(f"[MIGRATE] Không tạo được snapshot DB trước khi nâng cấp: {pre_backup}")
                if not verify_db_integrity(pre_backup):
                    try:
                        os.remove(pre_backup)
                    except OSError:
                        _log.debug("Không xóa được snapshot hỏng: %s", pre_backup, exc_info=True)
                    raise RuntimeError(f"[MIGRATE] Snapshot DB hỏng, dừng nâng cấp để bảo toàn dữ liệu: {pre_backup}")
                _log.info(
                    "[MIGRATE] Snapshot hợp lệ trước khi nâng cấp v%s -> v%d%s: %s",
                    cur_ver if cur_ver else "legacy",
                    _SCHEMA_VERSION,
                    f" (data migration {pending_data_migrations})" if pending_data_migrations else "",
                    pre_backup,
                )
        with _connect() as conn:
            create_core_tables(conn)
            create_game_economy_tables(conn)
            run_core_column_migrations(conn, _column_exists)
            create_market_job_tables(conn)
            # Chưa bump user_version ở đây: chỉ nâng sau khi toàn bộ data migration chạy xong.
            run_market_and_version_migrations(conn, _SCHEMA_VERSION, _column_exists, bump_version=False)
            applied = run_data_migrations(conn)
            if applied:
                _log.info("[MIGRATE] Đã áp data migration: %s", applied)
            conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION};")
            conn.commit()
            _log.info("[MIGRATE] Đã xác nhận schema v%d sau khi migration thành công", _SCHEMA_VERSION)
    # Chỉ dọn sau khi migration/snapshot thành công; thư mục backup có thể chưa tồn tại.
    if os.path.isdir(BACKUP_DIR):
        try:
            pruned = prune_legacy_backup_artifacts(BACKUP_DIR)
            if pruned["pre_removed"] or pruned["tmp_removed"]:
                _log.info(
                    "[MIGRATE] Dọn backup legacy: %d snapshot pre_v, %d tệp tạm",
                    pruned["pre_removed"],
                    pruned["tmp_removed"],
                )
        except OSError:
            _log.warning("[MIGRATE] Bỏ qua dọn backup legacy do lỗi I/O", exc_info=True)
    if callable(on_after_init):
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
        except sqlite3.Error as e:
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


def get_db_space_stats() -> dict[str, int | float]:
    """Thống kê dung lượng SQLite: số trang, trang trống, chế độ auto_vacuum và tỉ lệ trống."""
    page_count = 0
    freelist_count = 0
    auto_vacuum = 0
    page_size = 0
    try:
        with _DB_LOCK:
            with _connect() as conn:
                page_count = int(conn.execute("PRAGMA page_count;").fetchone()[0] or 0)
                freelist_count = int(conn.execute("PRAGMA freelist_count;").fetchone()[0] or 0)
                auto_vacuum = int(conn.execute("PRAGMA auto_vacuum;").fetchone()[0] or 0)
                page_size = int(conn.execute("PRAGMA page_size;").fetchone()[0] or 0)
    except sqlite3.Error as e:
        _log.warning("[VACUUM] Không đọc được thống kê dung lượng DB: %s", e)
    ratio = (freelist_count / page_count) if page_count > 0 else 0.0
    return {
        "page_count": page_count,
        "freelist_count": freelist_count,
        "auto_vacuum": auto_vacuum,
        "page_size": page_size,
        "freelist_ratio": round(float(ratio), 4),
    }


def prune_audit_logs(days: int = 90) -> int:
    """Xóa ``audit_logs`` cũ hơn ``days`` ngày (cột ``created_at`` dạng ISO text).

    Trả về số dòng đã xóa; lỗi SQLite được nuốt an toàn (trả 0) để không làm sập bot.
    ``days <= 0`` là cấu hình không hợp lệ -> không xóa gì (tránh xóa sạch nhầm).
    """
    try:
        retention_days = int(days)
    except (TypeError, ValueError):
        retention_days = 90
    if retention_days <= 0:
        return 0
    cutoff = (datetime.now(_VN_TZ) - timedelta(days=retention_days)).strftime("%Y-%m-%d %H:%M:%S")
    try:
        with _DB_LOCK:
            with _connect() as conn:
                cur = conn.execute(
                    "DELETE FROM audit_logs WHERE created_at <> '' AND created_at < ?",
                    (cutoff,),
                )
                return max(0, int(cur.rowcount or 0))
    except sqlite3.Error as e:
        _log.warning("[RETENTION] Không prune được audit_logs: %s", e)
        return 0


def prune_api_usage(days: int = 180) -> int:
    """Xóa ``api_usage_daily`` cũ hơn ``days`` ngày (cột ``date_str`` dạng ``YYYY-MM-DD``).

    Trả về số dòng đã xóa; lỗi SQLite được nuốt an toàn (trả 0) để không làm sập bot.
    ``days <= 0`` là cấu hình không hợp lệ -> không xóa gì (tránh xóa sạch nhầm).
    """
    try:
        retention_days = int(days)
    except (TypeError, ValueError):
        retention_days = 180
    if retention_days <= 0:
        return 0
    cutoff = (datetime.now(_VN_TZ) - timedelta(days=retention_days)).strftime("%Y-%m-%d")
    try:
        with _DB_LOCK:
            with _connect() as conn:
                cur = conn.execute(
                    "DELETE FROM api_usage_daily WHERE date_str <> '' AND date_str < ?",
                    (cutoff,),
                )
                return max(0, int(cur.rowcount or 0))
    except sqlite3.Error as e:
        _log.warning("[RETENTION] Không prune được api_usage_daily: %s", e)
        return 0


def prune_expired_game_cooldowns(now_ts: float | None = None) -> int:
    """Xóa các dòng ``game_cooldowns`` đã hết hạn (``ready_ts < now``).

    Trả về số dòng đã xóa; lỗi SQLite được nuốt an toàn (trả 0).
    """
    try:
        cutoff = time.time() if now_ts is None else float(now_ts)
    except (TypeError, ValueError):
        cutoff = time.time()
    try:
        with _DB_LOCK:
            with _connect() as conn:
                cur = conn.execute("DELETE FROM game_cooldowns WHERE ready_ts < ?", (cutoff,))
                return max(0, int(cur.rowcount or 0))
    except sqlite3.Error as e:
        _log.warning("[RETENTION] Không prune được game_cooldowns: %s", e)
        return 0


def prune_expired_ai_reply_cache(now_ts: float | None = None) -> int:
    """Xóa các dòng ``ai_reply_cache`` đã hết hạn (``expires_ts < now``).

    Trả về số dòng đã xóa; lỗi SQLite được nuốt an toàn (trả 0).
    """
    try:
        cutoff = time.time() if now_ts is None else float(now_ts)
    except (TypeError, ValueError):
        cutoff = time.time()
    try:
        with _DB_LOCK:
            with _connect() as conn:
                cur = conn.execute("DELETE FROM ai_reply_cache WHERE expires_ts < ?", (cutoff,))
                return max(0, int(cur.rowcount or 0))
    except sqlite3.Error as e:
        _log.warning("[RETENTION] Không prune được ai_reply_cache: %s", e)
        return 0


#: Các cột thống kê game được phép cộng/trừ qua ``bump_game_stat`` (whitelist chống SQL injection).
_GAME_STAT_COLUMNS = frozenset({
    "fish_count", "mine_count", "hunt_count", "chop_count", "smelt_count",
    "taixiu_wins", "taixiu_losses", "total_won", "total_lost", "tickets",
})

def ensure_game_stats_locked(conn: sqlite3.Connection, uid: str, display_name: str = "") -> None:
    """Tạo dòng ``game_stats`` nếu chưa có và cập nhật tên hiển thị (dùng trên connection sẵn có)."""
    now_iso = datetime.now(_VN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "INSERT OR IGNORE INTO game_stats (discord_id, display_name, updated_at) VALUES (?, ?, ?)",
        (uid, (display_name or uid)[:80], now_iso),
    )
    if display_name:
        conn.execute(
            "UPDATE game_stats SET display_name = ?, updated_at = ? WHERE discord_id = ?",
            (display_name[:80], now_iso, uid),
        )

def bump_game_stat(discord_id: str, display_name: str = "", **deltas: int) -> None:
    """Cộng/trừ các cột thống kê game (không cho âm) trong ``game_stats``.

    Chỉ chấp nhận cột trong ``_GAME_STAT_COLUMNS``; delta 0 bị bỏ qua.
    """
    uid = str(discord_id)
    updates = {k: int(v) for k, v in deltas.items() if k in _GAME_STAT_COLUMNS and int(v) != 0}
    if not updates:
        return
    with _DB_LOCK:
        with _connect() as conn:
            ensure_game_stats_locked(conn, uid, display_name)
            sets = ", ".join(f"{k} = MAX(0, {k} + ?)" for k in updates)
            vals = list(updates.values()) + [datetime.now(_VN_TZ).strftime("%Y-%m-%d %H:%M:%S"), uid]
            conn.execute(f"UPDATE game_stats SET {sets}, updated_at = ? WHERE discord_id = ?", vals)


def run_auto_maintenance_vacuum(
    pages: int = 200,
    full_vacuum_ratio: float = 0.30,
    min_free_pages: int = 100,
) -> str:
    """Thu hồi dung lượng SQLite theo chế độ auto_vacuum hiện tại.

    - ``auto_vacuum = 2`` (INCREMENTAL) và còn trang trống: ``PRAGMA incremental_vacuum(N)``
      -> ``"incremental"`` (nhẹ, không khóa DB lâu).
    - ``auto_vacuum = 0`` (NONE) nhưng DB đã phình đủ lớn (>= ``min_free_pages`` trang trống
      và tỉ lệ trống >= ``full_vacuum_ratio``): checkpoint PASSIVE, chuyển
      ``auto_vacuum = INCREMENTAL`` rồi ``VACUUM`` đúng 1 lần -> ``"full_vacuum_to_incremental"``.
    - Còn lại: ``"noop"``. Mọi ``OperationalError`` (DB bận/hết dung lượng) đều được nuốt
      an toàn và trả ``"noop"`` để không làm sập bot.

    Đầu mỗi lượt (nhịp 24h từ ``wal_maintenance_loop``) cũng chạy retention
    ``prune_audit_logs`` (90 ngày), ``prune_api_usage`` (180 ngày), dọn
    ``game_cooldowns`` / ``ai_reply_cache`` đã hết hạn. Lỗi retention
    chỉ ghi log và không chặn bước VACUUM. Các bảng sổ cái ``game_transactions`` /
    ``job_activity_logs`` KHÔNG bị prune.
    """
    # Retention chạy kèm nhịp VACUUM 24h (schedulers.py chỉ gọi hàm này mỗi 24h) để
    # không phải sửa vòng lặp 6h. Từng pruner tự nuốt lỗi; lớp này bảo vệ thêm để
    # maintenance luôn tiếp tục dù retention hỏng.
    retention_jobs = (
        ("audit_logs", prune_audit_logs),
        ("api_usage_daily", prune_api_usage),
        ("game_cooldowns", prune_expired_game_cooldowns),
        ("ai_reply_cache", prune_expired_ai_reply_cache),
    )
    for label, prune_fn in retention_jobs:
        try:
            removed = prune_fn()
            if removed:
                _log.info("[RETENTION] Đã xóa %d dòng %s quá hạn", removed, label)
        except Exception:  # noqa: BLE001 - retention không được làm hỏng VACUUM
            _log.warning("[RETENTION] Bỏ qua prune %s do lỗi", label, exc_info=True)

    max_pages = max(1, int(pages))
    min_free = max(1, int(min_free_pages))
    min_ratio = max(0.0, float(full_vacuum_ratio))
    with _DB_LOCK:
        stats = get_db_space_stats()
        if stats["auto_vacuum"] == 2:
            if stats["freelist_count"] <= 0:
                return "noop"
            try:
                with _connect() as conn:
                    conn.execute(f"PRAGMA incremental_vacuum({max_pages});")
                    conn.commit()
                    # WAL: checkpoint PASSIVE để phần trang vừa thu hồi rời tệp .db mà
                    # không chặn writer tới busy_timeout như TRUNCATE.
                    try:
                        conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
                    except sqlite3.OperationalError as cp_err:
                        _log.debug("[VACUUM] Bỏ qua checkpoint sau incremental_vacuum: %s", cp_err)
            except sqlite3.Error as e:  # gồm OperationalError: DB bận/khoá
                _log.warning("[VACUUM] incremental_vacuum lỗi, bỏ qua lượt này: %s", e)
                return "noop"
            _log.info(
                "[VACUUM] incremental_vacuum(%d) xong (freelist trước đó=%d trang)",
                max_pages,
                stats["freelist_count"],
            )
            return "incremental"
        if (
            stats["auto_vacuum"] == 0
            and stats["freelist_count"] >= min_free
            and stats["freelist_ratio"] >= min_ratio
        ):
            try:
                with _connect() as conn:
                    # VACUUM/checkpoint không được chạy trong transaction đang mở.
                    if conn.in_transaction:
                        conn.commit()
                    conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
                    conn.execute("PRAGMA auto_vacuum = INCREMENTAL;")
                    conn.execute("VACUUM;")
                    conn.commit()
                    # WAL: VACUUM ghi nội dung mới vào -wal, phải checkpoint lần nữa thì tệp
                    # .db mới thực sự nhỏ lại (nếu không dung lượng vẫn bị giữ). Dùng PASSIVE
                    # để không khóa writer trong suốt busy_timeout.
                    conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
                    conn.commit()
            except sqlite3.Error as e:  # gồm OperationalError: DB bận/thiếu chỗ
                _log.warning("[VACUUM] Bỏ qua VACUUM chuyển INCREMENTAL (DB bận/thiếu chỗ): %s", e)
                return "noop"
            _log.info(
                "[VACUUM] Đã VACUUM chuyển auto_vacuum=NONE -> INCREMENTAL (page_count=%s, freelist=%s, tỉ lệ=%s)",
                stats["page_count"],
                stats["freelist_count"],
                stats["freelist_ratio"],
            )
            return "full_vacuum_to_incremental"
        return "noop"


def prune_old_db_backups(
    backup_dir: str,
    prefix: str = "linhlung_db_",
    suffix: str = ".db",
    keep_last: int = 7,
    max_age_days: int = 14,
) -> int:
    """Xóa các bản sao lưu SQLite cũ vượt quá số lượng keep_last hoặc tuổi max_age_days."""
    bdir = Path(backup_dir)
    if not bdir.is_dir():
        return 0
    keep_n = max(1, int(keep_last))
    cutoff_ts = time.time() - max(0, int(max_age_days)) * 86400.0
    candidates = sorted(
        (f for f in bdir.iterdir() if f.is_file() and f.name.startswith(prefix) and f.name.endswith(suffix)),
        key=lambda f: f.stat().st_mtime,
        reverse=True,
    )
    removed = 0
    for idx, fpath in enumerate(candidates):
        too_many = idx >= keep_n
        too_old = max_age_days > 0 and idx > 0 and fpath.stat().st_mtime < cutoff_ts
        if too_many or too_old:
            try:
                fpath.unlink()
                removed += 1
            except OSError as e:
                _log.warning("[SQLITE-BACKUP] Không xóa được backup cũ %s: %s", fpath.name, e)
    return removed


def prune_legacy_backup_artifacts(
    backup_dir: str,
    keep_pre: int = 3,
    max_age_days: int = 30,
    tmp_max_age_hours: int = 24,
) -> dict[str, int]:
    """Dọn snapshot ``pre_v*.db`` và tệp tạm còn sót trong thư mục backup.

    - ``pre_v*.db``: giữ tối đa ``keep_pre`` bản mới nhất; xóa bản cũ hơn
      ``max_age_days``. Bản mới nhất luôn được giữ kể cả khi đã quá cũ.
    - Tệp tạm ``*.db.tmp``, ``*.restore.tmp``, ``*.tmp`` cũ hơn
      ``tmp_max_age_hours`` bị xóa (tránh rác sau backup/restore thất bại).
    - Không bao giờ đi theo symlink; mọi ``OSError`` chỉ ghi warning, không ném ra.
    - Trả ``{"pre_removed": n, "tmp_removed": m}``; gọi lại lần hai là idempotent.
    """
    result = {"pre_removed": 0, "tmp_removed": 0}
    if not os.path.isdir(backup_dir):
        return result
    keep_n = max(1, int(keep_pre))
    pre_cutoff = time.time() - max(0, int(max_age_days)) * 86400.0
    tmp_cutoff = time.time() - max(0, int(tmp_max_age_hours)) * 3600.0
    pre_entries: list[tuple[float, str]] = []
    tmp_entries: list[tuple[float, str]] = []
    try:
        with os.scandir(backup_dir) as entries:
            for entry in entries:
                try:
                    # is_symlink() trước is_file(): không stat/đọc xuyên qua symlink.
                    if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                        continue
                    mtime = float(entry.stat(follow_symlinks=False).st_mtime)
                except OSError as e:
                    _log.warning("[SQLITE-BACKUP] Không đọc được metadata %s: %s", entry.name, e)
                    continue
                name = entry.name
                if name.startswith("pre_v") and name.endswith(".db"):
                    pre_entries.append((mtime, entry.path))
                elif name.endswith((".db.tmp", ".restore.tmp", ".tmp")):
                    tmp_entries.append((mtime, entry.path))
    except OSError as e:
        _log.warning("[SQLITE-BACKUP] Không quét được thư mục backup %s: %s", backup_dir, e)
        return result

    # Mới nhất trước; index 0 không bao giờ bị xóa.
    pre_entries.sort(key=lambda item: item[0], reverse=True)
    for idx, (mtime, path) in enumerate(pre_entries):
        too_many = idx >= keep_n
        too_old = max_age_days > 0 and idx > 0 and mtime < pre_cutoff
        if not (too_many or too_old):
            continue
        try:
            os.unlink(path)
            result["pre_removed"] += 1
        except OSError as e:
            _log.warning("[SQLITE-BACKUP] Không xóa được snapshot legacy %s: %s", os.path.basename(path), e)

    if tmp_max_age_hours > 0:
        for mtime, path in tmp_entries:
            if mtime >= tmp_cutoff:
                continue
            try:
                os.unlink(path)
                result["tmp_removed"] += 1
            except OSError as e:
                _log.warning("[SQLITE-BACKUP] Không xóa được tệp tạm %s: %s", os.path.basename(path), e)
    return result


def _fsync_file(path: str) -> None:
    """Ép dữ liệu xuống đĩa trước khi đổi tên (atomic replace chỉ đảm bảo namespace)."""
    try:
        with open(path, "rb") as fh:
            os.fsync(fh.fileno())
    except OSError:
        _log.debug("Không fsync được tệp %s", path, exc_info=True)


def _fsync_dir(path: str) -> None:
    """fsync thư mục để mục tin cậy của tên tệp mới cũng bền vững."""
    if os.name == "nt":  # pragma: no cover - Windows không mở được thư mục
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        _log.debug("Không fsync được thư mục %s", path, exc_info=True)
    finally:
        os.close(fd)


def create_db_backup(
    dest_path: str,
    *,
    keep_last: int | None = None,
    max_age_days: int | None = None,
    prefix: str = "linhlung_db_",
) -> bool:
    tmp_path = f"{dest_path}.tmp"
    with _DB_LOCK:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            with _connect() as src:
                with contextlib.closing(sqlite3.connect(tmp_path)) as dst:
                    src.backup(dst)
                    # Backup API copy nguyên header WAL -> mở lại tệp backup sẽ sinh -wal/-shm,
                    # người dùng chỉ copy mỗi tệp .db dễ tưởng là mất dữ liệu. Chuyển về
                    # journal_mode=DELETE để bản sao lưu là 1 tệp tự chứa, phục hồi là xong.
                    try:
                        dst.execute("PRAGMA journal_mode=DELETE;")
                        dst.commit()
                    except sqlite3.Error:
                        _log.debug("Không chuyển được bản backup về journal_mode=DELETE", exc_info=True)
            for suffix in ("-wal", "-shm"):
                if os.path.exists(tmp_path + suffix):
                    try:
                        os.remove(tmp_path + suffix)
                    except OSError:
                        _log.debug("Không xoá được %s của bản backup tạm", tmp_path + suffix, exc_info=True)
            # fsync trước khi rename: nếu mất điện ngay sau os.replace, tệp đích có thể
            # rỗng/thiếu trang dù đã "đổi tên thành công".
            _fsync_file(tmp_path)
            os.replace(tmp_path, dest_path)
            _fsync_dir(os.path.dirname(os.path.abspath(dest_path)))
            ok = os.path.exists(dest_path) and os.path.getsize(dest_path) > 0
            if ok and not verify_db_integrity(dest_path):
                _log.warning("[SQLITE-BACKUP] Bản sao lưu không qua integrity_check: %s", dest_path)
                ok = False
            if ok and (keep_last is not None or max_age_days is not None):
                prune_old_db_backups(
                    os.path.dirname(os.path.abspath(dest_path)),
                    prefix=prefix,
                    keep_last=7 if keep_last is None else keep_last,
                    max_age_days=14 if max_age_days is None else max_age_days,
                )
            return ok
        except (sqlite3.Error, OSError) as e:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    _log.debug("Không xoá được file backup tạm %s", tmp_path, exc_info=True)
            _log.warning("[SQLITE-BACKUP] Lỗi backup DB: %s", e)
            return False


def create_periodic_db_backup(
    backup_dir: str,
    keep_last: int = 7,
    max_age_days: int = 14,
) -> str | None:
    """Tạo bản sao lưu định kỳ theo dấu thời gian và tự dọn bản cũ theo retention."""
    stamp = datetime.now(_VN_TZ).strftime("%Y%m%d_%H%M%S")
    dest_path = os.path.join(backup_dir, f"linhlung_db_{stamp}.db")
    ok = create_db_backup(dest_path, keep_last=keep_last, max_age_days=max_age_days)
    # Dọn snapshot pre_v cũ/tệp tạm mỗi lần backup định kỳ (kể cả khi backup lỗi) để
    # thư mục backups/ không phình theo thời gian. Hàm này không ném OSError.
    try:
        prune_legacy_backup_artifacts(backup_dir)
    except OSError:
        _log.warning("[SQLITE-BACKUP] Bỏ qua dọn backup legacy trong periodic backup", exc_info=True)
    return dest_path if ok else None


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
        except sqlite3.Error as e:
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
    currency: str = "nganphieu",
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
            conn.execute("UPDATE pending_bets SET settled_ts = ? WHERE round_id = ? AND settled_ts IS NULL", (time.time(), str(round_id)))
            cur = conn.execute("DELETE FROM pending_bets WHERE round_id = ?", (str(round_id),))
            return int(cur.rowcount or 0)


def refund_stale_pending_bets(max_age_sec: float = 120.0) -> list[dict[str, Any]]:
    """Hoàn cược dở dang quá hạn cho **cả 5 loại tiền** (sau restart/crash).

    Ánh xạ key tiền tệ -> cột SQLite lấy từ ``shared.currency`` nên không còn cảnh
    báo ``[PENDING-REFUND]`` treo vĩnh viễn như bản chỉ hoàn 2 loại tiền trước đây.
    Chấp nhận cả key mới (``nganphieu``...) lẫn key cũ (``ticket``, ``orbs``...);
    giá trị cũ đã được migration dữ liệu chuẩn hóa khi khởi động.
    """
    cutoff = time.time() - max(0.0, float(max_age_sec))
    refunded: list[dict[str, Any]] = []
    skipped: list[tuple[Any, ...]] = []
    now_iso = datetime.now(_VN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT id, round_id, game_type, discord_id, display_name, amount, currency "
                "FROM pending_bets WHERE created_ts <= ? AND settled_ts IS NULL ORDER BY id ASC",
                (cutoff,),
            ).fetchall()
            for r in rows:
                claim = conn.execute("UPDATE pending_bets SET settled_ts = ? WHERE id = ? AND settled_ts IS NULL", (time.time(), int(r["id"])))
                if not claim.rowcount:
                    continue
                uid = str(r["discord_id"])
                amt = int(r["amount"])
                rid = str(r["round_id"])
                gtype = str(r["game_type"])
                dname = str(r["display_name"] or uid)
                curr_raw = str(r["currency"] or "").strip().lower()
                ckey = normalize_key(curr_raw)
                if amt <= 0 or not ckey:
                    conn.execute("UPDATE pending_bets SET settled_ts = NULL WHERE id = ?", (int(r["id"]),))
                    skipped.append((r["id"], rid, r["currency"], amt))
                    continue
                col = CURRENCY_COLUMNS[ckey]
                curr_label = CURRENCY_LABELS[ckey]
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
                if ckey == "xu":
                    # Xu (cột tickets) được đồng bộ sang game_stats như add_currency.
                    conn.execute(
                        "INSERT INTO game_stats (discord_id, display_name, tickets, updated_at) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(discord_id) DO UPDATE SET tickets = tickets + ?",
                        (uid, dname[:80], amt, now_iso, amt),
                    )
                conn.execute(
                    "INSERT INTO game_transactions (discord_id, tx_type, amount, balance_after, currency, note, created_at) "
                    "VALUES (?, 'refund', ?, ?, ?, ?, ?)",
                    (uid, amt, bal_after, ckey, f"Hoàn cược tự động ({curr_label}) phiên gián đoạn {gtype} ({rid})", now_iso),
                )
                refunded.append({"round_id": rid, "game_type": gtype, "discord_id": uid, "amount": amt, "currency": ckey})
                conn.execute("DELETE FROM pending_bets WHERE id = ?", (int(r["id"]),))
    for bet_id, rid, raw_curr, amt in skipped:
        _log.warning(
            "[PENDING-REFUND] Bỏ qua xóa pending_bet id=%s round=%s currency=%r amount=%s (loại tiền không hợp lệ)",
            bet_id, rid, raw_curr, amt,
        )
    return refunded
