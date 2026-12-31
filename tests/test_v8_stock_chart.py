"""B4-08: hồi quy hiệu năng cho chart tuần và lịch sử giá cổ phiếu."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import contextlib
import os
import tempfile
import unittest
from unittest.mock import patch

import core.config as config
import economy.stock_ui as stock_ui
import services.db_core as db_core
import services.weekly_stock_chart as weekly_stock_chart


class _RecordingConnection:
    """Bọc sqlite3.Connection để ghi lại mọi câu SQL được thực thi."""

    def __init__(self, conn, statements):
        self._conn = conn
        self.statements = statements

    def execute(self, sql, parameters=()):
        self.statements.append(sql)
        return self._conn.execute(sql, parameters)

    def executemany(self, sql, seq_of_parameters):
        self.statements.append(sql)
        return self._conn.executemany(sql, seq_of_parameters)

    def __getattr__(self, name):
        return getattr(self._conn, name)


class TestV8StockChartPerformance(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "stock_chart.db")
        self._p1 = patch.object(config, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p1.start()
        self._p2.start()
        self._real_connect = db_core._connect
        db_core.init_db()

    def tearDown(self):
        self._p1.stop()
        self._p2.stop()
        self.tmpdir.cleanup()

    def _seed(self):
        with self._real_connect() as conn:
            stock_ui.ensure_and_drift_all_stocks_locked(conn)

    def _recording_connect(self, statements):
        @contextlib.contextmanager
        def _connect():
            with self._real_connect() as conn:
                yield _RecordingConnection(conn, statements)

        return _connect

    def test_fetch_weekly_series_dung_symbol_chuan_hoa_va_index(self):
        self._seed()
        statements = []
        with (
            patch.object(db_core, "_connect", self._recording_connect(statements)),
            patch.object(weekly_stock_chart, "_connect", self._recording_connect(statements)),
        ):
            series = weekly_stock_chart.fetch_weekly_stock_series("vaph")

        self.assertEqual(series["symbol"], "VAPH")
        self.assertTrue(series["points"])

        history_selects = [
            sql for sql in statements
            if "stock_price_history" in sql and sql.lstrip().upper().startswith("SELECT")
        ]
        self.assertTrue(history_selects, statements)
        for sql in history_selects:
            self.assertIn("symbol = ?", sql)
            self.assertNotIn("UPPER(", sql.upper())
            self.assertIn("timeframe", sql.lower())

        market_selects = [
            sql for sql in statements
            if "stock_market" in sql and sql.lstrip().upper().startswith("SELECT")
        ]
        self.assertTrue(market_selects, statements)
        for sql in market_selects:
            self.assertNotIn("UPPER(", sql.upper())

    def test_ensure_history_khong_con_n_plus_one(self):
        self._seed()
        statements = []
        with self._real_connect() as conn:
            proxy = _RecordingConnection(conn, statements)
            stocks = stock_ui.ensure_and_drift_all_stocks_locked(proxy)

        history_statements = [sql for sql in statements if "stock_price_history" in sql]
        print(
            f"[B4-08] So cau SQL cham stock_price_history trong MOT lan "
            f"ensure_and_drift_all_stocks_locked: {len(history_statements)}"
        )
        self.assertEqual(len(stocks), 21)
        self.assertLess(
            len(history_statements),
            12,
            f"Van con N+1: {len(history_statements)} cau SQL cham stock_price_history",
        )

    def test_ensure_and_drift_goi_hai_lan_giu_nguyen_gia_va_du_21_ma(self):
        with self._real_connect() as conn:
            first = stock_ui.ensure_and_drift_all_stocks_locked(conn)
        with self._real_connect() as conn:
            second = stock_ui.ensure_and_drift_all_stocks_locked(conn)

        self.assertEqual(set(first), set(stock_ui.STOCK_CATALOG))
        self.assertEqual(set(second), set(stock_ui.STOCK_CATALOG))
        for sym in stock_ui.STOCK_CATALOG:
            self.assertEqual(int(first[sym]["price"]), int(second[sym]["price"]), sym)
            self.assertEqual(int(first[sym]["prev_price"]), int(second[sym]["prev_price"]), sym)

    def test_ensure_history_truc_tiep_stats_none_van_append_va_trim(self):
        self._seed()
        with self._real_connect() as conn:
            price_row = conn.execute("SELECT price FROM stock_market WHERE symbol = ?", ("VAPH",)).fetchone()
            before = {}
            for tf, (_, count, _, _) in stock_ui.TIMEFRAMES.items():
                row = conn.execute(
                    "SELECT COUNT(*) AS c, MAX(ts) AS max_ts FROM stock_price_history "
                    "WHERE symbol = ? AND timeframe = ?",
                    ("VAPH", tf),
                ).fetchone()
                before[tf] = (int(row["c"]), float(row["max_ts"] or 0.0))

            max_span = max(count * step for _, count, step, _ in stock_ui.TIMEFRAMES.values())
            now_t = max(max_ts for _, max_ts in before.values()) + max_span + 1.0
            stock_ui._ensure_history_for_symbol_locked(
                conn, "VAPH", int(price_row["price"]), stock_ui.STOCK_CATALOG["VAPH"], now_t, stats=None
            )

            for tf, (_, count, _, _) in stock_ui.TIMEFRAMES.items():
                row = conn.execute(
                    "SELECT COUNT(*) AS c, MAX(ts) AS max_ts FROM stock_price_history "
                    "WHERE symbol = ? AND timeframe = ?",
                    ("VAPH", tf),
                ).fetchone()
                self.assertLessEqual(int(row["c"]), count, tf)
                self.assertGreater(int(row["c"]), 0, tf)
                self.assertGreater(float(row["max_ts"]), before[tf][1], tf)

    def test_fetch_weekly_series_fallback_khi_khong_co_lich_su(self):
        self._seed()
        with self._real_connect() as conn:
            conn.execute("DELETE FROM stock_price_history WHERE symbol = ?", ("VAPH",))
            row = conn.execute("SELECT price, prev_price FROM stock_market WHERE symbol = ?", ("VAPH",)).fetchone()

        series = weekly_stock_chart.fetch_weekly_stock_series("VAPH")
        self.assertEqual(len(series["points"]), 2)
        self.assertAlmostEqual(series["points"][-1][1], float(row["price"]), places=2)
        self.assertAlmostEqual(series["points"][0][1], float(row["prev_price"]), places=2)


if __name__ == "__main__":
    unittest.main()
