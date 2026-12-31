"""Kiểm thử toàn diện Giai đoạn 3:
- Log khi đóng bot tại main.py & thu hẹp except Exception
- Health monitor, RAM check & backup CLI
- Slash command autocomplete helpers (Kỳ Ngộ, cổ phiếu, công ty)
- Biểu đồ cổ phiếu tuần PNG (matplotlib / Pillow)
- Web Dashboard nội bộ (build_overview_data, render_dashboard_html)
"""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import core.commands_slash_service as slash_svc
import dashboard.app as dash_app
import services.db_core as db_core
import services.health_monitor as health_mod
import services.weekly_stock_chart as weekly_chart


class TestPhase3(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "p3_test.db")
        self._p = patch.object(db_core, "DB_PATH", self.db_path)
        self._p.start()
        db_core.close_all_connections()
        db_core.init_db()

    def tearDown(self):
        db_core.close_all_connections()
        self._p.stop()
        self._tmp.cleanup()

    def test_main_logs_on_bot_close_failure_no_silent_pass(self):
        src = Path("main.py").read_text(encoding="utf-8")
        self.assertNotIn("except Exception:\n                    pass", src)
        self.assertNotIn("except Exception:\n                pass", src)
        self.assertIn("_log.debug(", src)
        self.assertIn("if bot is not None:", src)

    def test_docker_files_exist(self):
        self.assertTrue(Path("Dockerfile").is_file())
        self.assertTrue(Path(".dockerignore").is_file())
        compose = Path("docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("./data:/app/data", compose)
        self.assertIn("./backups:/app/backups", compose)
        self.assertIn("healthcheck:", compose)

    def test_health_monitor_status_and_backup(self):
        bdir = os.path.join(self._tmp.name, "backups")
        os.makedirs(bdir, exist_ok=True)
        st = health_mod.collect_health_status(max_ram_mb=0, backup_dir=bdir)
        self.assertTrue(st["healthy"])
        self.assertTrue(st["db_ok"])
        self.assertEqual(st["schema_version"], 16)

        with patch.object(health_mod, "DEFAULT_BACKUP_DIR", bdir):
            rc = health_mod.main(["--backup", "--keep-last", "2"])
        self.assertEqual(rc, 0)
        self.assertGreaterEqual(len(list(Path(bdir).glob("linhlung_db_*.db"))), 1)

    def test_autocomplete_helpers(self):
        maps_all = slash_svc.autocomplete_ky_ngo_maps("")
        self.assertGreater(len(maps_all), 0)
        maps_bk = slash_svc.autocomplete_ky_ngo_maps("bien kinh")
        self.assertTrue(any("Biện Kinh" in m for m in maps_bk))

        stocks = slash_svc.autocomplete_stock_symbols("")
        self.assertIsInstance(stocks, list)

        corps = slash_svc.autocomplete_job_companies("")
        self.assertGreater(len(corps), 0)

    def test_weekly_stock_chart_png(self):
        with db_core._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO stock_market (symbol, name, sector, price, prev_price, updated_ts) "
                "VALUES ('TEST', 'Test Corp', 'Tech', 120, 100, 1700000000)"
            )
            for i in range(5):
                conn.execute(
                    "INSERT INTO stock_price_history (symbol, timeframe, ts, price) VALUES ('TEST', '1d', ?, ?)",
                    (1700000000 + i * 86400, 100 + i * 5),
                )
        png = weekly_chart.render_weekly_stock_chart_png("TEST", days=36500)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(png), 500)

    def test_dashboard_overview_and_html(self):
        bdir = os.path.join(self._tmp.name, "backups")
        os.makedirs(bdir, exist_ok=True)
        with db_core._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO economy_wallets (discord_id, display_name, balance, kct, last_daily_date, streak, updated_at) "
                "VALUES ('u1', 'Lan', 1500, 10, '2026-12-24', 3, '2026-12-24 00:00:00')"
            )
        data = dash_app.build_overview_data(backup_dir=bdir)
        self.assertEqual(data["economy"]["wallets"], 1)
        self.assertEqual(data["economy"]["total_xu"], 1500)
        self.assertEqual(data["economy"]["total_kct"], 10)
        page = dash_app.render_dashboard_html(data)
        self.assertIn("Linh Lung Bot — Dashboard Nội Bộ", page)
        self.assertIn("1,500", page)


if __name__ == "__main__":
    unittest.main()
