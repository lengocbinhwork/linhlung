"""Kiểm thử SQLite thread-local connection pool, nested transaction và backup retention."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import services.db_core as db_core


class TestDbPoolAndRetention(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "pool_test.db")
        self._p = patch.object(db_core, "DB_PATH", self.db_path)
        self._p.start()
        db_core.close_all_connections()
        db_core.init_db()

    def tearDown(self):
        db_core.close_all_connections()
        self._p.stop()
        self._tmp.cleanup()

    def test_pool_reuses_connection_and_runs_pragma_once(self):
        before = db_core.get_pool_stats()
        first_conn = None
        for _ in range(20):
            with db_core._connect() as conn:
                if first_conn is None:
                    first_conn = conn
                else:
                    self.assertIs(conn, first_conn)
                val = conn.execute("SELECT 1").fetchone()[0]
                self.assertEqual(val, 1)
        after = db_core.get_pool_stats()
        self.assertEqual(after["connections_opened"], before["connections_opened"])
        self.assertEqual(after["pragma_init_count"], before["pragma_init_count"])
        self.assertGreaterEqual(after["reuse_hits"] - before["reuse_hits"], 20)

    def test_nested_connect_shares_transaction_and_rolls_back(self):
        with self.assertRaises(RuntimeError):
            with db_core._connect() as outer:
                outer.execute(
                    "INSERT INTO audit_logs (actor_id, actor_name, channel_id, action, details, created_at) "
                    "VALUES ('u1', 'Test', 'c1', 'outer_act', 'd1', '2026-12-23 00:00:00')"
                )
                with db_core._connect() as inner:
                    self.assertIs(inner, outer)
                    inner.execute(
                        "INSERT INTO audit_logs (actor_id, actor_name, channel_id, action, details, created_at) "
                        "VALUES ('u2', 'Test', 'c1', 'inner_act', 'd2', '2026-12-23 00:00:00')"
                    )
                raise RuntimeError("boom")
        with db_core._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]
        self.assertEqual(cnt, 0)

    def test_db_path_switch_opens_separate_connection(self):
        db2 = os.path.join(self._tmp.name, "pool_test_2.db")
        with db_core._connect() as c1:
            c1.execute(
                "INSERT INTO audit_logs (actor_id, actor_name, channel_id, action, details, created_at) "
                "VALUES ('u1', 'DB1', 'c1', 'a1', '', '2026-12-23 00:00:00')"
            )
        with patch.object(db_core, "DB_PATH", db2):
            db_core.init_db()
            with db_core._connect() as c2:
                self.assertIsNot(c1, c2)
                cnt2 = c2.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]
                self.assertEqual(cnt2, 0)

    def test_periodic_backup_and_retention(self):
        bdir = Path(self._tmp.name) / "backups"
        bdir.mkdir()
        now = time.time()
        # Tạo 5 file backup cũ hơn tuổi max_age_days=14 và 4 file mới
        for i in range(9):
            fp = bdir / f"linhlung_db_2026120{i+1}_010000.db"
            fp.write_bytes(b"sqlite")
            age_days = 20 if i < 5 else (8 - i)
            ts = now - age_days * 86400
            os.utime(fp, (ts, ts))

        created = db_core.create_periodic_db_backup(str(bdir), keep_last=3, max_age_days=14)
        self.assertIsNotNone(created)
        self.assertTrue(os.path.isfile(created))
        remaining = sorted(f.name for f in bdir.glob("linhlung_db_*.db"))
        self.assertEqual(len(remaining), 3)
        self.assertIn(Path(created).name, remaining)

    def test_close_all_connections(self):
        with db_core._connect() as conn:
            conn.execute("SELECT 1")
        self.assertGreaterEqual(db_core.get_pool_stats()["open_connections"], 1)
        db_core.close_all_connections()
        self.assertEqual(db_core.get_pool_stats()["open_connections"], 0)


if __name__ == "__main__":
    unittest.main()
