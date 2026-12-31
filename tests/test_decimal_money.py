"""Kiểm tra phép tính tiền tệ dùng Decimal (không float) và helper sinh ID ngắn."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

from decimal import Decimal, ROUND_HALF_UP
import os
import random
import re
import tempfile
import unittest
from unittest.mock import patch

import core.config as config
import services.db_core as db_core
import economy.economy_plus as ep
import economy.stock_ui as stock_ui
from shared.game_constants import ID_ALPHABET, gen_short_id

_TAX_RE = re.compile(r"thuế 10% = ")


class TestDecimalHelpers(unittest.TestCase):
    def test_hang_so_tien_te_la_decimal(self):
        self.assertIsInstance(stock_ui.TRADE_TAX_RATE, Decimal)
        self.assertIsInstance(stock_ui.MAX_OWN_PCT, Decimal)
        self.assertEqual(stock_ui.TRADE_TAX_RATE, Decimal("0.10"))

    def test_thue_lam_tron_half_up(self):
        # 999 * 10% = 99.9 -> 100; 5 * 10% = 0.5 -> 1; 1000 * 10% = 100
        self.assertEqual(stock_ui._calc_tax(999), 100)
        self.assertEqual(stock_ui._calc_tax(5), 1)
        self.assertEqual(stock_ui._calc_tax(1000), 100)
        self.assertEqual(stock_ui._calc_tax(0), 0)

    def test_trung_binh_gia_giu_4_chu_so_thap_phan(self):
        avg = (Decimal(3) * Decimal("101.1111") + Decimal(3033)) / Decimal(6)
        avg = avg.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        self.assertEqual(avg, Decimal("556.0556"))
        self.assertIsInstance(stock_ui._db_float(avg), float)

    def test_doc_gia_tri_loat_tu_real_khong_mat_do_chinh_xac(self):
        # avg_cost lưu REAL nhưng được đọc lại qua Decimal(str(...)) như code thật.
        raw = stock_ui._db_float(Decimal("123.4567"))
        self.assertEqual(Decimal(str(raw)).quantize(Decimal("0.0001")), Decimal("123.4567"))


class TestBuySellExactMoney(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_money.db")
        self._p1 = patch.object(config, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p1.start()
        self._p2.start()
        db_core.init_db()
        ep.add_currency("m1", "Money", "nganphieu", 1_000_000)

    def tearDown(self):
        self._p1.stop()
        self._p2.stop()
        self.tmpdir.cleanup()

    def _balance(self) -> int:
        return int(ep.get_multi_wallet("m1")["nganphieu"])

    def test_mua_ban_tru_dung_so_nguyen(self):
        before = self._balance()
        info, _ = stock_ui.get_stock_history("VAPH", "1d")
        price = int(info["price"])
        ok, _ = stock_ui.buy_stock_v2("m1", "Money", "VAPH", 10)
        self.assertTrue(ok)
        gross = price * 10
        tax = stock_ui._calc_tax(gross)
        self.assertEqual(self._balance(), before - gross - tax)
        self.assertIsInstance(self._balance(), int)

        ok2, msg2 = stock_ui.sell_stock_v2("m1", "Money", "VAPH", 4)
        self.assertTrue(ok2, msg2)
        self.assertIn("Thực nhận", msg2)

    def test_pnl_dung_decimal_voi_avg_cost(self):
        info, _ = stock_ui.get_stock_history("VAPH", "1d")
        price = int(info["price"])
        stock_ui.buy_stock_v2("m1", "Money", "VAPH", 10)
        sell_gross = price * 4
        sell_tax = stock_ui._calc_tax(sell_gross)
        expected_pnl = int(
            (Decimal(sell_gross - sell_tax) - Decimal(str(float(price))) * Decimal(4)).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )
        ok, msg = stock_ui.sell_stock_v2("m1", "Money", "VAPH", 4)
        self.assertTrue(ok, msg)
        self.assertIn(f"{expected_pnl:+,}", msg)


class TestShortIdHelperDungChung(unittest.TestCase):
    def test_dinh_dang_va_do_dai(self):
        self.assertEqual(len(gen_short_id()), 6)
        self.assertEqual(len(gen_short_id("lx", 8)), 10)
        self.assertTrue(gen_short_id("lx", 8).startswith("lx"))
        self.assertTrue(set(gen_short_id("", 50)) <= set(ID_ALPHABET))

    def test_khong_dung_prng_tat_dinh(self):
        # secrets.choice không đi qua random.choices -> chặn random vẫn sinh được ID.
        with patch.object(random, "choices", side_effect=AssertionError("phải dùng secrets")):
            self.assertEqual(len(gen_short_id()), 6)

    def test_ba_noi_goi_dung_cung_helper(self):
        import community.community_games as cg
        import community.game_panels as gp

        self.assertEqual(len(cg._gen_round_id()), 6)
        self.assertEqual(len(gp._gen_round_id()), 6)
        with patch.object(cg, "gen_short_id", return_value="abc123") as m1, patch.object(
            gp, "gen_short_id", return_value="xyz789"
        ) as m2:
            self.assertEqual(cg._gen_round_id(), "abc123")
            self.assertEqual(gp._gen_round_id(), "xyz789")
            self.assertTrue(m1.called and m2.called)


if __name__ == "__main__":
    unittest.main()
