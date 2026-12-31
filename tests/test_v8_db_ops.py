"""Kiểm thử 4 hạng mục v8: dashboard pool, checkpoint PASSIVE, backup hygiene, retention.

B4-05: mỗi request dashboard phải đóng connection SQLite thread-local sau khi trả lời.
B4-06: ``run_auto_maintenance_vacuum`` chỉ dùng ``wal_checkpoint(PASSIVE)``.
B4-07: ``prune_legacy_backup_artifacts`` dọn snapshot ``pre_v*`` và tệp tạm.
B4-12: retention ``audit_logs`` / ``api_usage_daily`` + chỉ mục ``created_at``.
"""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import contextlib
import os
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import dashboard.app as dash
import services.db_core as db_core


class _DbCase(unittest.TestCase):
    """DB tạm + thư mục backup tạm cho mọi test (không đụng dữ liệu thật)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "v8.db")
        self.backup_dir = os.path.join(self._tmp.name, "backups")
        self._patches = [
            patch.object(db_core, "DB_PATH", self.db_path),
            patch.object(db_core, "BACKUP_DIR", self.backup_dir),
        ]
        for p in self._patches:
            p.start()
        db_core.close_all_connections()

    def tearDown(self):
        db_core.close_all_connections()
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()


class _RecordingConnection:
    """Proxy ghi lại mọi câu lệnh SQL chạy qua một connection SQLite thật."""

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn
        self.statements: list[str] = []

    def execute(self, sql, *args, **kwargs):
        self.statements.append(str(sql))
        return self._conn.execute(sql, *args, **kwargs)

    def commit(self) -> None:
        self.statements.append("COMMIT")
        self._conn.commit()

    def rollback(self) -> None:
        self.statements.append("ROLLBACK")
        self._conn.rollback()

    @property
    def in_transaction(self) -> bool:
        return self._conn.in_transaction


# ==============================================================================
# B4-06: checkpoint PASSIVE, không chặn writer bằng TRUNCATE
# ==============================================================================
class TestPassiveVacuumCheckpoint(_DbCase):
    def _run_vacuum_with_recorder(self, stats: dict) -> tuple[str, list[str]]:
        raw = sqlite3.connect(self.db_path)
        proxy = _RecordingConnection(raw)

        @contextlib.contextmanager
        def _fake_connect():
            yield proxy

        try:
            with (
                patch.object(db_core, "get_db_space_stats", return_value=stats),
                patch.object(db_core, "_connect", _fake_connect),
            ):
                result = db_core.run_auto_maintenance_vacuum()
        finally:
            raw.close()
        return result, proxy.statements

    def test_vacuum_branch_dung_passive_va_khong_truncate(self):
        self._init_db()
        result, statements = self._run_vacuum_with_recorder(
            {
                "page_count": 1000,
                "freelist_count": 500,
                "auto_vacuum": 0,
                "page_size": 4096,
                "freelist_ratio": 0.5,
            }
        )
        upper = [s.strip().upper() for s in statements]
        joined = "\n".join(upper)
        self.assertEqual(result, "full_vacuum_to_incremental")
        self.assertIn("WAL_CHECKPOINT(PASSIVE)", joined)
        self.assertIn("VACUUM", joined)
        self.assertNotIn("TRUNCATE", joined)
        self.assertLess(
            upper.index("PRAGMA AUTO_VACUUM = INCREMENTAL;"),
            next(i for i, s in enumerate(upper) if s.startswith("VACUUM")),
        )

    def test_incremental_branch_dung_passive_va_khong_truncate(self):
        self._init_db()
        result, statements = self._run_vacuum_with_recorder(
            {
                "page_count": 1000,
                "freelist_count": 500,
                "auto_vacuum": 2,
                "page_size": 4096,
                "freelist_ratio": 0.5,
            }
        )
        upper = [s.strip().upper() for s in statements]
        joined = "\n".join(upper)
        self.assertEqual(result, "incremental")
        self.assertIn("WAL_CHECKPOINT(PASSIVE)", joined)
        self.assertNotIn("TRUNCATE", joined)

    def test_retention_chay_dau_vong_va_loi_khong_lam_hong_vacuum(self):
        self._init_db()
        calls: list[str] = []

        def _boom_audit() -> int:
            calls.append("audit")
            raise sqlite3.OperationalError("database is locked")

        def _api() -> int:
            calls.append("api")
            raise sqlite3.OperationalError("database is locked")

        with (
            patch.object(db_core, "get_db_space_stats", return_value={"auto_vacuum": 1, "freelist_count": 0,
                                                                      "page_count": 10, "page_size": 4096,
                                                                      "freelist_ratio": 0.0}),
            patch.object(db_core, "prune_audit_logs", side_effect=_boom_audit),
            patch.object(db_core, "prune_api_usage", side_effect=_api),
        ):
            self.assertEqual(db_core.run_auto_maintenance_vacuum(), "noop")
        self.assertEqual(calls, ["audit", "api"])

    def _init_db(self) -> None:
        db_core.init_db()


# ==============================================================================
# B4-05: ThreadingHTTPServer không được giữ connection SQLite theo thread
# ==============================================================================
class TestDashboardThreadPoolCleanup(_DbCase):
    def _serve(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), dash.DashboardHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        return server, thread, base

    def _stop(self, server, thread) -> None:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    def test_get_health_dong_connection_sau_khi_tra_loi(self):
        db_core.init_db()
        before = db_core.get_pool_stats()["open_connections"]
        server, thread, base = self._serve()
        try:
            for _ in range(3):
                with urllib.request.urlopen(base + "/health", timeout=10) as resp:
                    self.assertEqual(resp.status, 200)
                    resp.read()
        finally:
            self._stop(server, thread)
        after = db_core.get_pool_stats()["open_connections"]
        self.assertEqual(after, before, "connection thread-local phải được đóng sau mỗi request")

    def test_post_admin_bi_tu_choi_cung_dong_connection(self):
        db_core.init_db()
        before = db_core.get_pool_stats()["open_connections"]
        server, thread, base = self._serve()
        try:
            with patch.dict(os.environ, {dash.ADMIN_TOKEN_ENV: ""}):
                for _ in range(3):
                    req = urllib.request.Request(
                        base + "/api/admin/shop",
                        data=b"{}",
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    try:
                        with urllib.request.urlopen(req, timeout=10) as resp:
                            resp.read()
                    except urllib.error.HTTPError as exc:
                        exc.read()
                        exc.close()
        finally:
            self._stop(server, thread)
        after = db_core.get_pool_stats()["open_connections"]
        self.assertEqual(after, before, "nhánh POST cũng phải đóng connection sau khi trả lời")


# ==============================================================================
# B4-07: dọn snapshot pre_v* và tệp tạm còn sót
# ==============================================================================
class TestPruneLegacyBackupArtifacts(_DbCase):
    def _make_file(self, name: str, age_sec: float, content: bytes = b"x") -> str:
        path = os.path.join(self.backup_dir, name)
        with open(path, "wb") as fh:
            fh.write(content)
        ts = time.time() - age_sec
        os.utime(path, (ts, ts))
        return path

    def test_giu_newest_xoa_pre_cu_va_tmp_cu(self):
        os.makedirs(self.backup_dir)
        day = 86400.0
        old = [self._make_file(f"pre_v15_2026010{i}_000000.db", 90 * day) for i in range(1, 6)]
        newest = self._make_file("pre_v15_20260106_000000.db", 60.0)
        tmp = self._make_file("a.db.tmp", 48 * 3600.0)

        result = db_core.prune_legacy_backup_artifacts(self.backup_dir)

        self.assertEqual(result, {"pre_removed": 5, "tmp_removed": 1})
        self.assertTrue(os.path.isfile(newest), "snapshot pre_v mới nhất phải được giữ")
        for path in old:
            self.assertFalse(os.path.exists(path), f"snapshot cũ phải bị xóa: {path}")
        self.assertFalse(os.path.exists(tmp))
        self.assertEqual(
            [n for n in os.listdir(self.backup_dir) if n.startswith("pre_v") and n.endswith(".db")],
            [os.path.basename(newest)],
        )

        again = db_core.prune_legacy_backup_artifacts(self.backup_dir)
        self.assertEqual(again, {"pre_removed": 0, "tmp_removed": 0}, "lần 2 phải idempotent")

    def test_newest_pre_v_du_cu_van_duoc_giu(self):
        os.makedirs(self.backup_dir)
        only = self._make_file("pre_v15_legacy_000000.db", 365 * 86400.0)
        self.assertEqual(
            db_core.prune_legacy_backup_artifacts(self.backup_dir, keep_pre=1),
            {"pre_removed": 0, "tmp_removed": 0},
        )
        self.assertTrue(os.path.isfile(only))

    def test_xoa_du_cac_mau_tmp_va_khong_theo_symlink(self):
        os.makedirs(self.backup_dir)
        old_ts = time.time() - 48 * 3600.0
        tmp_names = ["b.db.tmp", "c.restore.tmp", "d.tmp"]
        for name in tmp_names:
            path = self._make_file(name, 48 * 3600.0)
            os.utime(path, (old_ts, old_ts))
        fresh = self._make_file("fresh.tmp", 60.0)

        target = os.path.join(self._tmp.name, "outside.db")
        with open(target, "wb") as fh:
            fh.write(b"outside")
        link = os.path.join(self.backup_dir, "pre_v15_link.db")
        os.symlink(target, link)

        result = db_core.prune_legacy_backup_artifacts(self.backup_dir)

        self.assertEqual(result, {"pre_removed": 0, "tmp_removed": 3})
        for name in tmp_names:
            self.assertFalse(os.path.exists(os.path.join(self.backup_dir, name)))
        self.assertTrue(os.path.isfile(fresh), "tệp tạm còn mới không được xóa")
        self.assertTrue(os.path.isfile(target), "không được xóa đích của symlink")
        self.assertTrue(os.path.islink(link), "không được xóa/đi theo symlink")


# ==============================================================================
# B4-12: retention audit_logs / api_usage_daily + chỉ mục created_at
# ==============================================================================
class TestRetentionAndIndex(_DbCase):
    def test_prune_audit_logs_va_api_usage_dung_cot_thoi_gian(self):
        db_core.init_db()
        now = datetime.now(db_core._VN_TZ)
        old_audit = (now - timedelta(days=200)).strftime("%Y-%m-%d %H:%M:%S")
        fresh_audit = now.strftime("%Y-%m-%d %H:%M:%S")
        old_date = (now - timedelta(days=200)).strftime("%Y-%m-%d")
        fresh_date = now.strftime("%Y-%m-%d")

        with db_core._connect() as conn:
            conn.execute(
                "INSERT INTO audit_logs (actor_id, actor_name, channel_id, action, details, created_at) "
                "VALUES ('u1', 'A', 'c1', 'old', '', ?)",
                (old_audit,),
            )
            conn.execute(
                "INSERT INTO audit_logs (actor_id, actor_name, channel_id, action, details, created_at) "
                "VALUES ('u2', 'B', 'c1', 'fresh', '', ?)",
                (fresh_audit,),
            )
            conn.execute(
                "INSERT INTO api_usage_daily (date_str, task_type, calls, ok_calls, err_429, err_auth, input_chars, output_chars) "
                "VALUES (?, 'old', 1, 1, 0, 0, 0, 0)",
                (old_date,),
            )
            conn.execute(
                "INSERT INTO api_usage_daily (date_str, task_type, calls, ok_calls, err_429, err_auth, input_chars, output_chars) "
                "VALUES (?, 'fresh', 1, 1, 0, 0, 0, 0)",
                (fresh_date,),
            )
            # Sổ cái kinh tế không được prune.
            conn.execute(
                "INSERT INTO game_transactions (discord_id, tx_type, amount, balance_after, note, created_at) "
                "VALUES ('ledger', 'test', 1, 1, '', ?)",
                (old_audit,),
            )
            conn.execute(
                "INSERT INTO job_activity_logs (discord_id, company, action, created_ts) "
                "VALUES ('ledger', 'co', 'test', ?)",
                ((now - timedelta(days=200)).timestamp(),),
            )

        self.assertEqual(db_core.prune_audit_logs(days=90), 1)
        self.assertEqual(db_core.prune_api_usage(days=180), 1)

        with db_core._connect() as conn:
            actions = [r[0] for r in conn.execute("SELECT action FROM audit_logs ORDER BY id").fetchall()]
            self.assertEqual(actions, ["fresh"])
            dates = [r[0] for r in conn.execute("SELECT date_str FROM api_usage_daily ORDER BY task_type").fetchall()]
            self.assertEqual(dates, [fresh_date])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM game_transactions").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM job_activity_logs").fetchone()[0], 1)

    def test_chi_muc_audit_logs_created_at_ton_tai_sau_init_db(self):
        db_core.init_db()
        with db_core._connect() as conn:
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_audit_logs_created_at'"
            ).fetchone()
        self.assertIsNotNone(row, "init_db phải tạo idx_audit_logs_created_at (idempotent)")
        # Gọi lại lần nữa để chắc chắn CREATE INDEX IF NOT EXISTS không lỗi.
        db_core.init_db()
        with db_core._connect() as conn:
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_audit_logs_created_at'"
            ).fetchone()
        self.assertIsNotNone(row)


if __name__ == "__main__":
    unittest.main()
