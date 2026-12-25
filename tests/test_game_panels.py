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
