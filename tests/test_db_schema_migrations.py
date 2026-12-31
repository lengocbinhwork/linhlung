"""Test trực tiếp services/db_schema.py: nâng cấp schema nhiều phiên bản + data migration."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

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
        self.backup_dir = os.path.join(self.tmpdir.name, "backups")
        os.makedirs(self.backup_dir, exist_ok=True)
        self._p1 = patch.object(config, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p3 = patch.object(db_core, "BACKUP_DIR", self.backup_dir)
        self._p1.start()
        self._p2.start()
        self._p3.start()

    def tearDown(self):
        self._p3.stop()
        self._p2.stop()
        self._p1.stop()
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

    def test_chi_muc_sau_init_dung_chuan(self):
        """Bỏ 2 chỉ mục dư trên ROWID, thêm 3 chỉ mục tra cứu; giữ idx_game_rounds_created_at."""
        db_core.init_db()
        with self._conn() as conn:
            names = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }
        for extra in ("idx_ai_reply_cache_expires", "idx_stock_holdings_symbol", "idx_pending_bets_user"):
            self.assertIn(extra, names)
        for removed in ("idx_short_memory_id", "idx_audit_logs_id"):
            self.assertNotIn(removed, names)
        self.assertIn("idx_game_rounds_created_at", names)
        self.assertIn("idx_audit_logs_created_at", names)
        self.assertEqual(len(names), 16)

    def test_data_migration_v2_don_du_lieu_rac(self):
        db_core.init_db()
        with self._conn() as conn:
            conn.execute("INSERT INTO user_inventory (discord_id, item_id, qty) VALUES ('u1', 'het_hang', 0)")
            conn.execute("INSERT INTO user_inventory (discord_id, item_id, qty) VALUES ('u1', 'am', -3)")
            conn.execute("INSERT INTO user_inventory (discord_id, item_id, qty) VALUES ('u1', 'con_dung', 5)")
            rows = [
                ("r_old", "25/12/2026 13:05:09"),
                ("r_iso", "2026-12-25 13:05:09"),
                ("r_bad", "99/99/2026 13:05:09"),
                ("r_short", "25/12/2026"),
                ("r_empty", ""),
            ]
            conn.executemany("INSERT INTO game_rounds (round_id, created_at) VALUES (?, ?)", rows)
            # Giả lập DB cũ còn 2 chỉ mục dư + chưa chạy migration 2
            conn.execute("CREATE INDEX idx_short_memory_id ON short_memory(id)")
            conn.execute("CREATE INDEX idx_audit_logs_id ON audit_logs(id)")
            v1_before = conn.execute("SELECT name, applied_at FROM schema_migrations WHERE version = 1").fetchone()
            conn.execute("DELETE FROM schema_migrations WHERE version = 2")
            conn.commit()

            self.assertEqual(db_schema.run_data_migrations(conn), [2])
            conn.commit()

            indexes = {
                r["name"]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
            }
            self.assertNotIn("idx_short_memory_id", indexes)
            self.assertNotIn("idx_audit_logs_id", indexes)
            items = {r["item_id"] for r in conn.execute("SELECT item_id FROM user_inventory").fetchall()}
            self.assertEqual(items, {"con_dung"})
            created = {
                r["round_id"]: r["created_at"] for r in conn.execute("SELECT round_id, created_at FROM game_rounds").fetchall()
            }
            self.assertEqual(created["r_old"], "2026-12-25 13:05:09")
            self.assertEqual(created["r_iso"], "2026-12-25 13:05:09")  # ISO giữ nguyên
            self.assertEqual(created["r_bad"], "99/99/2026 13:05:09")  # ngày không hợp lệ: không sửa
            self.assertEqual(created["r_short"], "25/12/2026")
            self.assertEqual(created["r_empty"], "")
            v1_after = conn.execute("SELECT name, applied_at FROM schema_migrations WHERE version = 1").fetchone()
            self.assertEqual(v1_after["name"], "currency_keys_v17_v61")
            self.assertEqual(v1_after["applied_at"], v1_before["applied_at"])

            # Idempotent: chạy lại không áp gì thêm, dữ liệu không đổi
            self.assertEqual(db_schema.run_data_migrations(conn), [])
            self.assertEqual(
                conn.execute("SELECT created_at FROM game_rounds WHERE round_id = 'r_old'").fetchone()[0],
                "2026-12-25 13:05:09",
            )
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM user_inventory").fetchone()[0], 1)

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
            rows = {
                int(r["version"]): str(r["name"])
                for r in conn.execute("SELECT version, name FROM schema_migrations").fetchall()
            }
        self.assertEqual(rows.get(1), "currency_keys_v17_v61")
        self.assertEqual(rows.get(2), "index_and_legacy_data_cleanup_v17_v64")
        self.assertEqual(sorted(rows), [v for v, _n, _f in db_schema.DATA_MIGRATIONS])


if __name__ == "__main__":
    unittest.main()
