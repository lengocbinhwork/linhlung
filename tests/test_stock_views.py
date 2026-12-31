"""Test trực tiếp economy/stock_views.py (builder tách khỏi stock_ui)."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import os
import tempfile
import unittest
from unittest.mock import patch

import discord

import core.config as config
import services.db_core as db_core
import economy.stock_ui as su
import economy.stock_views as sv


def _stocks() -> dict[str, dict]:
    _, stocks = su.build_market_recap()
    return stocks


class TestStockViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.classes = sv.build_stock_view_classes(su)

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "views.db")
        self._p1 = patch.object(config, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p1.start()
        self._p2.start()
        db_core.init_db()

    def tearDown(self):
        self._p1.stop()
        self._p2.stop()
        self.tmpdir.cleanup()

    def test_tra_ve_du_cac_lop_ui(self):
        self.assertEqual(set(self.classes), {"StockHubView", "StockDetailView", "StockTradeModal"})
        for name, obj in self.classes.items():
            self.assertIsInstance(obj, type, name)
            self.assertTrue(issubclass(obj, (discord.ui.View, discord.ui.Modal)), name)

    def test_hub_co_select_21_ma(self):
        hub = self.classes["StockHubView"](owner_id="u1", stocks=_stocks())
        self.assertEqual(hub.owner_id, "u1")
        selects = [c for c in hub.children if isinstance(c, discord.ui.Select)]
        self.assertEqual(len(selects), 1)
        self.assertEqual(len(selects[0].options), 21)

    def test_detail_co_nut_mua_ban(self):
        stocks = _stocks()
        detail = self.classes["StockDetailView"](
            owner_id="u1",
            stocks=stocks,
            sym="VAPH",
            timeframe="1d",
            info=stocks["VAPH"],
            owned=10,
        )
        self.assertEqual((detail.owner_id, detail.sym, detail.timeframe), ("u1", "VAPH", "1d"))
        labels = [getattr(c, "label", "") for c in detail.children]
        self.assertTrue(any("Mua" in x for x in labels), labels)
        self.assertTrue(any("Bán" in x for x in labels), labels)

    def test_trade_modal_giu_tham_so(self):
        modal = self.classes["StockTradeModal"](owner_id="u2", sym="VAPH", mode="sell", timeframe="1h")
        self.assertEqual((modal.owner_id, modal.sym, modal.mode, modal.timeframe), ("u2", "VAPH", "sell", "1h"))

    def test_builder_tra_rong_khi_thieu_discord(self):
        class _NoDiscord:
            discord = None

        self.assertEqual(sv.build_stock_view_classes(_NoDiscord()), {})


if __name__ == "__main__":
    unittest.main()
