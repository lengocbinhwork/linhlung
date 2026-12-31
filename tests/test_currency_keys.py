"""Chặn tái phạm quy ước 5 loại tiền "Nghịch Thủy Hàn" (T07/T08).

Bảo vệ 3 bất biến:
1. Key nội bộ không chứa dấu ``_`` (quy ước đặt lệnh ``s``/``S``).
2. Cột SQLite của ``economy_wallets`` KHÔNG đổi tên (không migration schema).
3. Data migration chuyển key cũ chạy đúng một lần (idempotent).
"""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import os
import tempfile
import unittest
from unittest.mock import patch

import economy.economy_plus as ep
import services.db_core as db_core
import services.db_schema as db_schema
import shared.currency as sc

EXPECTED_NEW_KEYS = {"nganphieu", "xu", "vanngockhoa", "vanngocmay", "vanngocnap"}
EXPECTED_COLUMNS = {
    "nganphieu": "balance",
    "xu": "tickets",
    "vanngockhoa": "orbs",
    "vanngocmay": "rubies",
    "vanngocnap": "kct",
}


class TestCurrencyKeyNaming(unittest.TestCase):
    def test_key_khong_chua_dau_gach_duoi(self):
        for key in ep.CURRENCY_META:
            self.assertNotIn("_", key, f"Key tiền tệ không được chứa '_': {key!r}")
        for key in sc.CURRENCY_COLUMNS:
            self.assertNotIn("_", key)

    def test_du_5_loai_tien(self):
        self.assertEqual(set(ep.CURRENCY_META), EXPECTED_NEW_KEYS)
        self.assertEqual(set(sc.CURRENCY_COLUMNS), EXPECTED_NEW_KEYS)

    def test_cot_sqlite_giu_nguyen(self):
        self.assertEqual(sc.CURRENCY_COLUMNS, EXPECTED_COLUMNS)
        for key, meta in ep.CURRENCY_META.items():
            self.assertEqual(meta["col"], EXPECTED_COLUMNS[key])
        import sqlite3

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        try:
            db_schema.create_core_tables(conn)
            db_schema.create_game_economy_tables(conn)
            db_schema.run_core_column_migrations(conn, db_core._column_exists)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(economy_wallets)")}
        finally:
            conn.close()
        for col in EXPECTED_COLUMNS.values():
            self.assertIn(col, cols, f"Thiếu cột {col} trong economy_wallets")

    def test_viet_tat_duy_nhat(self):
        abbrs = [m["abbr"] for m in ep.CURRENCY_META.values()]
        self.assertEqual(len(abbrs), len(set(abbrs)))
        for key, meta in ep.CURRENCY_META.items():
            self.assertEqual(ep.normalize_currency(meta["abbr"]), key)

    def test_ten_cu_van_hoat_dong(self):
        for legacy, expected in (
            ("np", "nganphieu"),
            ("ticket", "xu"),
            ("tickets", "xu"),
            ("ve", "xu"),
            ("orb", "vanngockhoa"),
            ("orbs", "vanngockhoa"),
            ("ruby", "vanngocmay"),
            ("rubies", "vanngocmay"),
            ("kct", "vanngocnap"),
            ("gem", "vanngocnap"),
        ):
            self.assertEqual(ep.normalize_currency(legacy), expected, legacy)
        self.assertIsNone(ep.normalize_currency("credits"))

    def test_p2p_chi_cho_ba_loai(self):
        self.assertEqual(set(ep.TRANSFERABLE_CURRENCIES), {"nganphieu", "xu", "vanngocnap"})
        for blocked in ("vanngockhoa", "vanngocmay"):
            self.assertFalse(ep.CURRENCY_META[blocked].get("transferable", True))


class TestCurrencyDataMigration(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "cur.db")
        self.backup_dir = os.path.join(self.tmpdir.name, "backups")
        os.makedirs(self.backup_dir, exist_ok=True)
        self._p = patch.object(db_core, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "BACKUP_DIR", self.backup_dir)
        self._p.start()
        self._p2.start()

    def tearDown(self):
        self._p2.stop()
        self._p.stop()
        self.tmpdir.cleanup()

    def _pending(self, rid: str, currency: str) -> None:
        with db_core._connect() as conn:
            conn.execute(
                "INSERT INTO pending_bets (round_id, game_type, discord_id, display_name, amount, currency, created_ts) "
                "VALUES (?, 'test', 'u1', 'U1', 1, ?, 0)",
                (rid, currency),
            )

    def _currencies(self) -> dict[str, str]:
        with db_core._connect() as conn:
            return {r["round_id"]: r["currency"] for r in conn.execute("SELECT round_id, currency FROM pending_bets")}

    def test_migration_chuyen_key_cu_sang_key_moi(self):
        db_core.init_db()
        for i, key in enumerate(("xu", "ticket", "orbs", "ruby", "kct", "nganphieu")):
            self._pending(f"r{i}", key)
        # Giả lập DB cũ chưa chạy data migration.
        with db_core._connect() as conn:
            conn.execute("DELETE FROM schema_migrations")
        db_core.init_db()
        self.assertEqual(
            self._currencies(),
            {
                "r0": "nganphieu",
                "r1": "xu",
                "r2": "vanngockhoa",
                "r3": "vanngocmay",
                "r4": "vanngocnap",
                "r5": "nganphieu",
            },
        )

    def test_migration_chi_chay_mot_lan(self):
        db_core.init_db()
        self._pending("r_new_xu", "xu")
        db_core.init_db()  # lần 2: migration đã đánh dấu -> không được đổi "xu" thành "nganphieu"
        self.assertEqual(self._currencies(), {"r_new_xu": "xu"})
        with db_core._connect() as conn:
            versions = [int(r[0]) for r in conn.execute("SELECT version FROM schema_migrations")]
        self.assertEqual(versions, [1, 2])

    def test_bang_schema_migrations_ton_tai(self):
        db_core.init_db()
        with db_core._connect() as conn:
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
        self.assertIsNotNone(row)


if __name__ == "__main__":
    unittest.main()
