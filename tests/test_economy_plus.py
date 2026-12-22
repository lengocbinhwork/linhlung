import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import core.config as config
import services.db_core as db_core
import economy.economy_plus as ep


class TestEconomyPlus(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_ep.db")
        self._p1 = patch.object(config, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p1.start()
        self._p2.start()
        db_core.init_db()

    def tearDown(self):
        self._p1.stop()
        self._p2.stop()
        self.tmpdir.cleanup()

    def test_multi_currency_and_ticket_convert(self):
        ep.add_currency("u1", "Alice", "ticket", 3)
        ep.add_currency("u1", "Alice", "kct", 5)
        ep.add_currency("u1", "Alice", "orbs", 20)
        ep.add_currency("u1", "Alice", "ruby", 1)

        mw = ep.get_multi_wallet("u1", "Alice")
        self.assertEqual(mw["ticket"], 3)
        self.assertEqual(mw["kct"], 5)
        self.assertEqual(mw["orbs"], 20)
        self.assertEqual(mw["ruby"], 1)

        ok, msg = ep.convert_ticket_to_xu("u1", "Alice", 2)
        self.assertTrue(ok)
        mw2 = ep.get_multi_wallet("u1", "Alice")
        self.assertEqual(mw2["ticket"], 1)
        self.assertGreaterEqual(mw2["xu"], 300)  # 100 start + min 200

        txt = ep.format_multi_wallet("u1", "Alice")
        self.assertIn("KCT", txt)
        self.assertIn("Orbs", txt)
        self.assertIn("Ngọc Hồng", txt)

    def test_transfer_currency_atomic(self):
        ep.add_currency("u1", "Alice", "kct", 10)
        ok_bad, _ = ep.transfer_currency("u1", "Alice", "u2", "Bob", "kct", 50)
        self.assertFalse(ok_bad)

        ok, _ = ep.transfer_currency("u1", "Alice", "u2", "Bob", "kct", 4)
        self.assertTrue(ok)
        self.assertEqual(ep.get_multi_wallet("u1")["kct"], 6)
        self.assertEqual(ep.get_multi_wallet("u2")["kct"], 4)

    def test_corporate_job_and_shift(self):
        ok_fail, _ = ep.do_work_shift("u1", "Alice")
        self.assertFalse(ok_fail)

        ok_apply, msg = ep.apply_job("u1", "Alice", "next")
        self.assertTrue(ok_apply)
        self.assertIn("NEXT", msg)

        ok_work, _ = ep.do_work_shift("u1", "Alice")
        self.assertTrue(ok_work)
        # Immediate retry hits cooldown
        ok_cd, msg_cd = ep.do_work_shift("u1", "Alice")
        self.assertFalse(ok_cd)
        self.assertIn("nghỉ giữa ca", msg_cd)

        info = ep.get_job_info_text("u1", "Alice")
        self.assertIn("NEXT Tech", info)

    def test_stock_market_buy_sell_and_leaderboard(self):
        ep.add_currency("u1", "Alice", "xu", 5000)
        board = ep.get_stock_board_text()
        self.assertIn("SUSI", board)

        ok_buy, _ = ep.buy_stock("u1", "Alice", "SUSI", 10)
        self.assertTrue(ok_buy)
        port = ep.get_portfolio_text("u1", "Alice")
        self.assertIn("SUSI", port)

        title, rows = ep.get_extended_leaderboard("cp", 5)
        self.assertIn("Cổ Đông", title)
        self.assertEqual(len(rows), 1)

        ok_sell, _ = ep.sell_stock("u1", "Alice", "SUSI", 10)
        self.assertTrue(ok_sell)
        self.assertIn("chưa sở hữu", ep.get_portfolio_text("u1", "Alice"))

    def test_minigames(self):
        ep.add_currency("u1", "Alice", "xu", 10000)
        ep.add_currency("u1", "Alice", "orbs", 30)

        for fn_args in (
            (ep.play_baucua, ("u1", "Alice", "bau", 50)),
            (ep.play_coinflip, ("u1", "Alice", "h", 50)),
            (ep.play_dice, ("u1", "Alice", 6, 50)),
            (ep.play_hilo, ("u1", "Alice", "cao", 50)),
            (ep.play_lucky_wheel, ("u1", "Alice", "xu")),
            (ep.play_lucky_wheel, ("u1", "Alice", "orbs")),
            (ep.play_guess_number, ("u1", "Alice", 7)),
        ):
            ok, msg = fn_args[0](*fn_args[1])
            self.assertTrue(ok, f"Failed {fn_args[0].__name__}: {msg}")

    def test_red_envelope_create_and_claim(self):
        ep.add_currency("u1", "Alice", "xu", 2000)
        ok, _, eid = ep.create_red_envelope("u1", "Alice", 500, 3)
        self.assertTrue(ok)
        self.assertTrue(eid.startswith("lx"))

        ok1, _ = ep.claim_red_envelope(eid, "u2", "Bob")
        self.assertTrue(ok1)
        ok_dup, _ = ep.claim_red_envelope(eid, "u2", "Bob")
        self.assertFalse(ok_dup)
        ok2, _ = ep.claim_red_envelope(eid, "u3", "Charlie")
        ok3, _ = ep.claim_red_envelope(eid, "u4", "Dave")
        self.assertTrue(ok2 and ok3)
        ok_empty, _ = ep.claim_red_envelope(eid, "u5", "Eve")
        self.assertFalse(ok_empty)

    def test_titles_and_province(self):
        ep.add_currency("u1", "Alice", "xu", 6000)
        ok, _ = ep.handle_title_command("u1", "Alice", ["canthu"])
        self.assertTrue(ok)
        ok_p, _ = ep.set_province("u1", "Alice", "Bắc Ninh")
        self.assertTrue(ok_p)
        mw = ep.get_multi_wallet("u1", "Alice")
        self.assertEqual(mw["title"], "canthu")
        self.assertEqual(mw["province"], "Bắc Ninh")

    def test_no_underscores_in_prefix_commands(self):
        src = Path("economy/economy_router.py").read_text(encoding="utf-8")
        start = src.find("async def handle_economy_plus_command")
        body = src[start:]
        cmds = set(re.findall(r'cmd\s*(?:==|in)\s*(?:"([^"]+)"|\(([^)]+)\))', body))
        for single, grp in cmds:
            tokens = [single] if single else re.findall(r'"([^"]+)"', grp)
            for t in tokens:
                self.assertNotIn("_", t, f"Prefix command contains underscore: {t}")
                self.assertTrue(t.startswith("s"), f"Prefix command does not start with s: {t}")


if __name__ == "__main__":
    unittest.main()
