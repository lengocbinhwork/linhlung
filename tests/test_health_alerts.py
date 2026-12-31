"""Test cảnh báo webhook & healthcheck (drill Giai đoạn 3, không cần Docker)."""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import services.health_monitor as health


class _Sink(BaseHTTPRequestHandler):
    received: list[dict] = []

    def log_message(self, fmt, *args):  # pragma: no cover
        return

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        type(self).received.append(json.loads(body.decode("utf-8")))
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()


class TestHealthAlerts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Sink)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}/hook"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def test_gui_canh_bao_ram_cao_qua_webhook(self):
        _Sink.received.clear()
        ok = health.send_alert_webhook("[TEST] RAM cao 900/512 MB", self.url)
        self.assertTrue(ok)
        self.assertEqual(len(_Sink.received), 1)
        self.assertIn("RAM cao", _Sink.received[0]["content"])

    def test_url_khong_hop_le_tra_false(self):
        self.assertFalse(health.send_alert_webhook("x", ""))
        self.assertFalse(health.send_alert_webhook("x", "file:///etc/passwd"))

    def test_healthcheck_cli_tra_1_va_gui_alert_khi_khong_khoe(self):
        unhealthy = {
            "healthy": False,
            "db_ok": False,
            "rss_mb": 900.0,
            "max_ram_mb": 512.0,
            "db_error": "locked",
        }
        sent: list[str] = []
        with patch.object(health, "collect_health_status", return_value=unhealthy), \
             patch.object(health, "send_alert_webhook", side_effect=lambda m, u=None: sent.append(m) or True):
            rc = health.main(["--check"])
        self.assertEqual(rc, 1)
        self.assertEqual(len(sent), 1)
        self.assertIn("ram=900.0/512.0", sent[0])


if __name__ == "__main__":
    unittest.main()
