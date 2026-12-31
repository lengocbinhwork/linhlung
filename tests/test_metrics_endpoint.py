"""T12b: endpoint /metrics (Prometheus text exposition)."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from dashboard.app import DashboardHandler, collect_prometheus_metrics


class TestPrometheusMetrics(unittest.TestCase):
    def test_text_exposition_co_metric_bat_buoc(self):
        text = collect_prometheus_metrics()
        for name in (
            "linhlung_up",
            "linhlung_uptime_seconds",
            "linhlung_db_size_bytes",
            "linhlung_process_rss_bytes",
            "linhlung_ai_calls_total",
            "linhlung_ai_circuit_open",
        ):
            self.assertIn(f"{name} ", text)
        for line in text.splitlines():
            if line.startswith("#") or not line.strip():
                continue
            self.assertRegex(line, r"^[a-z_]+ [0-9.eE+-]+$", line)
        self.assertIn("linhlung_up 1", text)

    def test_http_metrics_tra_ve_plaintext(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), DashboardHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/metrics"
            with urllib.request.urlopen(url, timeout=5) as resp:
                body = resp.read().decode("utf-8")
                self.assertEqual(resp.status, 200)
                self.assertIn("text/plain", resp.headers.get("Content-Type", ""))
            self.assertIn("linhlung_up 1", body)
            self.assertIn("linhlung_schema_version", body)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
