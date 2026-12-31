"""Kiểm tra cấu hình Docker Compose (Giai đoạn 3) — không cần Docker daemon.

Môi trường Termux/Android không chạy được `docker compose up --build`, nên test
này chốt các yêu cầu tối thiểu: volume dữ liệu, healthcheck và chỉ publish
dashboard ra loopback. Phần parse cấu trúc YAML chỉ chạy khi có PyYAML.
"""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "docker-compose.yml"

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


class TestDockerComposeConfig(unittest.TestCase):
    def test_compose_ton_tai_va_co_du_dich_vu(self):
        self.assertTrue(COMPOSE.is_file())
        text = COMPOSE.read_text(encoding="utf-8")
        for svc in ("linhlung-bot:", "backup:", "dashboard:"):
            self.assertIn(svc, text)

    def test_volume_du_lieu_va_healthcheck(self):
        text = COMPOSE.read_text(encoding="utf-8")
        for vol in ("./data:/app/data", "./backups:/app/backups", "./chat_logs:/app/chat_logs"):
            self.assertIn(vol, text)
        self.assertIn("services.health_monitor", text)
        self.assertIn("--check", text)
        self.assertIn("healthcheck:", text)

    def test_dashboard_chi_publish_loopback_va_can_token(self):
        text = COMPOSE.read_text(encoding="utf-8")
        self.assertIn('"127.0.0.1:8080:8080"', text)
        self.assertNotIn('"0.0.0.0:8080:8080"', text)
        self.assertIn("DASHBOARD_ADMIN_TOKEN=", text)
        self.assertIn("DASHBOARD_ALLOW_ANY_BIND=1", text)

    def test_cung_hoa_bao_mat_va_gioi_han_tai_nguyen(self):
        """T05: cap_drop, no-new-privileges, giới hạn RAM/CPU và xoay vòng log."""
        text = COMPOSE.read_text(encoding="utf-8")
        self.assertIn("cap_drop:", text)
        self.assertIn("- ALL", text)
        self.assertIn("no-new-privileges:true", text)
        self.assertIn("logging:", text)
        self.assertIn("max-size:", text)
        self.assertIn("max-file:", text)
        self.assertIn("memory: 768M", text)
        self.assertIn("BOT_RUNNING_LOCK_FILE=/app/data/bot_running.lock", text)

    @unittest.skipUnless(yaml is not None, "PyYAML chưa cài (không bắt buộc khi chạy bot)")
    def test_parse_yaml_hop_le(self):
        data = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
        services = data["services"]
        self.assertEqual(services["dashboard"]["ports"], ["127.0.0.1:8080:8080"])
        self.assertIn("./data:/app/data", services["linhlung-bot"]["volumes"])
        self.assertEqual(
            services["linhlung-bot"]["healthcheck"]["test"],
            ["CMD", "python3", "-m", "services.health_monitor", "--check"],
        )
        for name in ("linhlung-bot", "backup", "dashboard"):
            svc = services[name]
            self.assertEqual(svc["cap_drop"], ["ALL"])
            self.assertEqual(svc["security_opt"], ["no-new-privileges:true"])
            self.assertIn("resources", svc["deploy"])
            self.assertEqual(svc["logging"]["options"]["max-file"], "5")


if __name__ == "__main__":
    unittest.main()
