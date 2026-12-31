from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import os
import tempfile
import unittest
from unittest.mock import patch

import core.config as config
import services.db_core as db_core
import economy.economy_plus as ep
import community.game_panels as gp


class TestGamePanels(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_gp.db")
        self._p1 = patch.object(config, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p1.start()
        self._p2.start()
        db_core.init_db()

    def tearDown(self):
        self._p1.stop()
        self._p2.stop()
        self.tmpdir.cleanup()

    def test_quick_bet_over_cap_warning(self):
        prefs = {"quick_bet_amount": 10_000, "presets": [50, 100, 250, 500, 1000], "all_games_enabled": True, "game_enabled": True}
        txt = gp.build_quick_bet_text("caothap", prefs)
        self.assertIn("vượt giới hạn tối đa", txt)
        self.assertIn("1,000", txt)

    def test_now_str_dung_iso_de_sap_xep_dung(self):
        """_now_str phải là ISO (YYYY-MM-DD HH:MM:SS) để ORDER BY created_at khớp thời gian thật."""
        import re

        txt = gp._now_str()
        self.assertRegex(txt, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        self.assertIsNotNone(re.match(r"^20\d{2}-", txt))

    def test_round_duoc_luu_voi_created_at_iso(self):
        gp._save_round_db("r_iso", "baucua", "c1", "kết quả", [1, 2, 3], 6, {})
        gp._save_round_db("r_iso2", "baucua", "c1", "kết quả", [1, 2, 3], 6, {})
        with db_core._connect() as conn:
            rows = conn.execute("SELECT round_id, created_at FROM game_rounds ORDER BY round_id").fetchall()
            # Sắp theo chuỗi phải trùng sắp theo thời gian thực
            ordered = conn.execute("SELECT round_id FROM game_rounds ORDER BY created_at, round_id").fetchall()
        self.assertEqual([r["round_id"] for r in rows], ["r_iso", "r_iso2"])
        for r in rows:
            self.assertRegex(r["created_at"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        self.assertEqual([r["round_id"] for r in ordered], ["r_iso", "r_iso2"])

    def test_baucua_round_bet_and_settle(self):
        ep.add_currency("u1", "Alice", "nganphieu", 5000)
        st = {"game_key": "baucua", "round_id": "abc123", "active": True, "bets": {}}
        ok, _ = gp.place_round_bet(st, "u1", "Alice", "bau", 1000)
        self.assertTrue(ok)
        ok_dup, _ = gp.place_round_bet(st, "u1", "Alice", "cua", 500)
        self.assertFalse(ok_dup)
        lines = gp.settle_baucua_round(st, ["bau", "bau", "ca"])
        self.assertTrue(any("thắng" in x and "×2" in x for x in lines))
        self.assertEqual(ep.get_multi_wallet("u1")["nganphieu"], 7100)  # 5100 - 1000 + 3000

    def test_traffic_light_round_and_odds(self):
        ep.add_currency("u1", "Alice", "nganphieu", 1000)
        st = {"game_key": "giaothong", "round_id": "tl0001", "round_no": 1, "active": True, "bets": {}}
        ok, _ = gp.place_round_bet(st, "u1", "Alice", "no", 100)
        self.assertTrue(ok)
        lines = gp.settle_traffic_round(st, "no")
        self.assertTrue(any("x15.0" in x for x in lines))
        self.assertEqual(ep.get_multi_wallet("u1")["nganphieu"], 2500)  # 1100 - 100 + 1500

    def test_hilo_card_round_and_cap(self):
        ep.add_currency("u1", "Alice", "nganphieu", 5000)
        st = {"game_key": "caothap", "round_id": "hl0001", "active": True, "bets": {}}
        ok_over, _ = gp.place_round_bet(st, "u1", "Alice", "cao", 5000)
        self.assertFalse(ok_over)  # Exceeds 1,000 cap
        ok, _ = gp.place_round_bet(st, "u1", "Alice", "cao", 500)
        self.assertTrue(ok)
        lbl, lines = gp.settle_hilo_round(st, 9, 12)  # 9 -> Q
        self.assertEqual(lbl, "CAO HƠN")
        self.assertTrue(any("thắng" in x for x in lines))
        self.assertEqual(ep.get_multi_wallet("u1")["nganphieu"], 5600)  # 5100 - 500 + 1000


if __name__ == "__main__":
    unittest.main()
