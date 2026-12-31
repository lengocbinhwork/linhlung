from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import os
import tempfile
import unittest
from unittest.mock import patch

import core.config as config
import services.db_core as db_core
import economy.economy_plus as ep
import economy.stock_ui as stock_ui


class TestStockUI(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_stock.db")
        self._p1 = patch.object(config, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p1.start()
        self._p2.start()
        db_core.init_db()

    def tearDown(self):
        self._p1.stop()
        self._p2.stop()
        self.tmpdir.cleanup()

    def test_21_companies_and_four_timeframes(self):
        recap, stocks = stock_ui.build_market_recap()
        self.assertEqual(len(stocks), 21)
        self.assertIn("Tóm tắt thị trường lúc", recap)
        self.assertEqual(stocks["NOOD"]["bankrupt"], 1)
        self.assertEqual(stocks["NOOD"]["price"], 0)

        for tf, (_, expected_cnt, _, _) in stock_ui.TIMEFRAMES.items():
            info, pts = stock_ui.get_stock_history("VAPH", tf)
            self.assertEqual(len(pts), expected_cnt, tf)
            # Last point should match live price
            self.assertAlmostEqual(pts[-1][1], float(info["price"]), delta=1.0)
            png = stock_ui.render_stock_chart_png("VAPH", tf)
            self.assertTrue(png.startswith(b"\x89PNG"), tf)
            self.assertGreater(len(png), 5000)

    def test_buy_sell_with_10pct_tax_and_5pct_cap(self):
        ep.add_currency("u1", "Alice", "nganphieu", 50_000_000)
        # Bankrupt stock cannot be bought
        ok_n, msg_n = stock_ui.buy_stock_v2("u1", "Alice", "NOOD", 1)
        self.assertFalse(ok_n)
        self.assertIn("phá sản", msg_n)

        # Zero-liquidity stock cannot be bought
        ok_m, _ = stock_ui.buy_stock_v2("u1", "Alice", "MEME", 1)
        self.assertFalse(ok_m)

        # VAPH total_shares=4000 -> 5% cap = 200 shares
        ok_cap, msg_cap = stock_ui.buy_stock_v2("u1", "Alice", "VAPH", 201)
        self.assertFalse(ok_cap)
        self.assertIn("200", msg_cap)

        # Buy 10 VAPH: deducts gross * 1.10
        info, _ = stock_ui.get_stock_history("VAPH", "1d")
        price = int(info["price"])
        expected_cost = price * 10 + int(round(price * 10 * 0.10))
        bal_before = ep.get_multi_wallet("u1")["nganphieu"]
        ok_b, _ = stock_ui.buy_stock_v2("u1", "Alice", "VAPH", 10)
        self.assertTrue(ok_b)
        self.assertEqual(ep.get_multi_wallet("u1")["nganphieu"], bal_before - expected_cost)
        self.assertEqual(stock_ui.get_user_holding("u1", "VAPH"), 10)

        # Sell 10 VAPH: credits gross * 0.90
        expected_net = price * 10 - int(round(price * 10 * 0.10))
        bal_mid = ep.get_multi_wallet("u1")["nganphieu"]
        ok_s, _ = stock_ui.sell_stock_v2("u1", "Alice", "VAPH", 10)
        self.assertTrue(ok_s)
        self.assertEqual(ep.get_multi_wallet("u1")["nganphieu"], bal_mid + expected_net)
        self.assertEqual(stock_ui.get_user_holding("u1", "VAPH"), 0)



    def test_stub_discord_without_modal_safe(self):
        import importlib
        import types
        fake = types.ModuleType("discord")
        fake.ui = types.ModuleType("discord.ui")
        with patch.object(stock_ui, "discord", fake):
            sent = []
            class _FakeChan:
                async def send(self, content=None, **kw):
                    sent.append(content)
            import asyncio
            asyncio.run(stock_ui.send_stock_hub(_FakeChan(), "u1"))
            self.assertEqual(len(sent), 1)
            self.assertIn("Tóm tắt thị trường", sent[0])


if __name__ == "__main__":
    unittest.main()
