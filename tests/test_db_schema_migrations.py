"""Test trực tiếp services/db_schema.py: nâng cấp schema nhiều phiên bản + data migration."""
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import core.config as config
import services.db_core as db_core
import services.db_schema as db_schema


class TestSchemaUpgradePath(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "schema.db")
        self._p1 = patch.object(config, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p1.start()
        self._p2.start()

    def tearDown(self):
        self._p1.stop()
        self._p2.stop()
        self.tmpdir.cleanup()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def test_init_db_lap_lai_khong_doi_du_lieu(self):
        db_core.init_db()
        with self._conn() as conn:
            v1 = conn.execute("PRAGMA user_version").fetchone()[0]
            n1 = conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
        db_core.init_db()
        with self._conn() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], v1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0], n1)
            rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
        self.assertIn(1, [int(r[0]) for r in rows])

    def test_data_migration_chay_mot_lan(self):
        db_core.init_db()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO pending_bets (round_id, game_type, discord_id, amount, currency, created_ts) "
                "VALUES ('r1', 'taixiu', 'u1', 50, 'ticket', 0)"
            )
            conn.execute(
                "INSERT INTO pending_bets (round_id, game_type, discord_id, amount, currency, created_ts) "
                "VALUES ('r2', 'taixiu', 'u2', 70, 'orbs', 0)"
            )
            conn.execute("DELETE FROM schema_migrations WHERE version = 1")
            conn.commit()
            applied = db_schema.run_data_migrations(conn)
            conn.commit()
            self.assertEqual(applied, [1])
            keys = {r[0] for r in conn.execute("SELECT currency FROM pending_bets").fetchall()}
            self.assertEqual(keys, {"xu", "vanngockhoa"})
            # Lần 2: không chạy lại, dữ liệu không đổi
            self.assertEqual(db_schema.run_data_migrations(conn), [])
            keys2 = {r[0] for r in conn.execute("SELECT currency FROM pending_bets").fetchall()}
            self.assertEqual(keys2, {"xu", "vanngockhoa"})

    def test_schema_migrations_co_ten_va_thoi_diem(self):
        db_core.init_db()
        with self._conn() as conn:
            row = conn.execute("SELECT version, name, applied_at FROM schema_migrations WHERE version = 1").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["name"], "currency_keys_v17_v61")
        self.assertTrue(str(row["applied_at"]))

    def test_column_exists_chan_bang_ngoai_allowlist(self):
        with self._conn() as conn:
            db_schema.create_core_tables(conn)
            self.assertTrue(db_core._column_exists(conn, "knowledge", "fact"))
            with self.assertRaises(ValueError):
                db_core._column_exists(conn, "sqlite_master; DROP TABLE knowledge", "fact")
            with self.assertRaises(ValueError):
                db_core._column_exists(conn, "khong_ton_tai", "x")

    def test_migration_checked_va_fresh_db(self):
        # DB trắng: init_db tạo đủ bảng cốt lõi và đánh dấu migration đã chạy.
        db_core.init_db()
        with self._conn() as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertTrue({"economy_wallets", "pending_bets", "stock_holdings", "schema_migrations"} <= tables)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
