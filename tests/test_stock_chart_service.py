"""Test trực tiếp economy/stock_chart_service.py (vẽ PNG tách khỏi stock_ui)."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import os
import tempfile
import unittest
from unittest.mock import patch

import core.config as config
import services.db_core as db_core
import economy.stock_ui as su
import economy.stock_chart_service as scs


class TestStockChartService(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "chart.db")
        self._p1 = patch.object(config, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p1.start()
        self._p2.start()
        db_core.init_db()

    def tearDown(self):
        self._p1.stop()
        self._p2.stop()
        self.tmpdir.cleanup()

    def test_render_png_cho_ca_4_khung(self):
        for tf in su.TIMEFRAMES:
            png = scs.render_stock_chart_png("VAPH", tf)
            self.assertTrue(png.startswith(b"\x89PNG"), tf)
            self.assertGreater(len(png), 5000, tf)

    def test_timeframe_la_fallback_ve_1d(self):
        bad = scs.render_stock_chart_png("VAPH", "khong_ton_tai")
        good = scs.render_stock_chart_png("VAPH", "1d")
        self.assertEqual(len(bad), len(good))

    def test_format_tick_theo_khung(self):
        ts = 1_700_000_000.0
        for tf in su.TIMEFRAMES:
            txt = scs._format_tick(ts, tf)
            self.assertIsInstance(txt, str)
            self.assertTrue(txt.strip(), tf)

    def test_ma_khong_hop_le(self):
        with self.assertRaises((KeyError, ValueError)):
            scs.render_stock_chart_png("KHONGCO", "1d")


if __name__ == "__main__":
    unittest.main()
