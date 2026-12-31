"""T12d: snapshot + integrity check trước khi nâng PRAGMA user_version."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import glob
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import services.db_core as db_core
import services.db_schema as db_schema


class TestMigrationSnapshot(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.db_path = os.path.join(self.tmp, "bot.db")
        self.backup_dir = os.path.join(self.tmp, "backups")
        self._patches = [
            patch.object(db_core, "DB_PATH", self.db_path),
            patch.object(db_core, "BACKUP_DIR", self.backup_dir),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def _make_legacy_db(self):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("CREATE TABLE legacy_data (id INTEGER PRIMARY KEY, val TEXT);")
            conn.execute("INSERT INTO legacy_data(val) VALUES ('giữ nguyên');")
            conn.execute("PRAGMA user_version = 0;")
            conn.commit()
        finally:
            conn.close()

    def _user_version(self):
        conn = sqlite3.connect(self.db_path)
        try:
            return int(conn.execute("PRAGMA user_version;").fetchone()[0])
        finally:
            conn.close()

    def test_db_legacy_duoc_snapshot_va_nang_version(self):
        self._make_legacy_db()
        db_core.init_db()
        self.assertEqual(self._user_version(), db_core._SCHEMA_VERSION)
        snapshots = glob.glob(os.path.join(self.backup_dir, "pre_v*_*.db"))
        self.assertEqual(len(snapshots), 1, snapshots)
        self.assertTrue(db_core.verify_db_integrity(snapshots[0]))
        # Dữ liệu cũ vẫn còn sau migration.
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute("SELECT val FROM legacy_data;").fetchone()
        finally:
            conn.close()
        self.assertEqual(row[0], "giữ nguyên")

    def test_backup_that_bai_thi_khong_nang_version(self):
        self._make_legacy_db()
        with patch.object(db_core, "create_db_backup", return_value=False):
            with self.assertRaises(RuntimeError):
                db_core.init_db()
        self.assertEqual(self._user_version(), 0)

    def test_snapshot_hong_thi_dung_migration(self):
        self._make_legacy_db()
        with patch.object(db_core, "verify_db_integrity", return_value=False):
            with self.assertRaises(RuntimeError):
                db_core.init_db()
        self.assertEqual(self._user_version(), 0)
        self.assertEqual(glob.glob(os.path.join(self.backup_dir, "pre_v*_*.db")), [])

    def test_db_da_dung_version_khong_tao_snapshot(self):
        self._make_legacy_db()
        db_core.init_db()  # lượt đầu: nâng version + chạy hết data migration
        for f in glob.glob(os.path.join(self.backup_dir, "pre_v*_*.db")):
            os.remove(f)
        db_core.init_db()  # không còn gì để migrate -> không snapshot thêm
        self.assertEqual(glob.glob(os.path.join(self.backup_dir, "pre_v*_*.db")), [])

    def test_db_dung_version_nhung_con_data_migration_thi_van_snapshot(self):
        """DB đã ở đúng user_version nhưng còn data migration mới -> phải sao lưu trước khi sửa dữ liệu."""
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("CREATE TABLE du_lieu (id INTEGER PRIMARY KEY, val TEXT);")
            conn.execute("INSERT INTO du_lieu(val) VALUES ('giữ nguyên');")
            conn.execute(f"PRAGMA user_version = {db_core._SCHEMA_VERSION};")
            conn.commit()
        finally:
            conn.close()
        db_core.init_db()
        snapshots = glob.glob(os.path.join(self.backup_dir, "pre_v*_*.db"))
        self.assertEqual(len(snapshots), 1, snapshots)
        self.assertIn("_dm", os.path.basename(snapshots[0]))
        self.assertTrue(db_core.verify_db_integrity(snapshots[0]))
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT val FROM du_lieu;").fetchone()[0], "giữ nguyên")
        finally:
            conn.close()

    def test_bump_version_false_giu_nguyen_user_version(self):
        conn = sqlite3.connect(self.db_path)
        try:
            db_schema.create_core_tables(conn)
            db_schema.create_game_economy_tables(conn)
            db_schema.create_market_job_tables(conn)
            db_schema.run_market_and_version_migrations(
                conn,
                db_core._SCHEMA_VERSION,
                lambda c, t, col: any(
                    str(r[1]).lower() == col.lower() for r in c.execute(f"PRAGMA table_info({t});")
                ),
                bump_version=False,
            )
            self.assertEqual(int(conn.execute("PRAGMA user_version;").fetchone()[0]), 0)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
