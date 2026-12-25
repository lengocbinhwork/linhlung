"""Kiểm tra sức khỏe bot (SQLite, RAM, backup định kỳ) và cảnh báo webhook tùy chọn.

Chỉ phụ thuộc shared/ và services.db_core (0 phụ thuộc ngược).
Chạy CLI:
  python3 -m services.health_monitor --check
  python3 -m services.health_monitor --backup
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from shared.config import BACKUP_DIR, DB_PATH
from shared.logger_setup import get_logger
from services.db_core import create_periodic_db_backup, get_pool_stats, get_pragma_status

_log = get_logger("health_monitor")

DEFAULT_BACKUP_DIR = BACKUP_DIR
DEFAULT_MAX_RAM_MB = float(os.getenv("HEALTH_MAX_RAM_MB", "512") or 512)
DEFAULT_ALERT_WEBHOOK_URL = os.getenv("HEALTH_ALERT_WEBHOOK_URL", "").strip()


def get_process_rss_mb() -> float:
    """Đọc mức RAM RSS hiện tại của tiến trình (MB)."""
    try:
        status_path = Path("/proc/self/status")
        if status_path.is_file():
            for line in status_path.read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return round(int(parts[1]) / 1024.0, 2)
    except (OSError, ValueError):
        _log.debug("Không đọc được VmRSS từ /proc/self/status", exc_info=True)
    try:
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(float(rss) / 1024.0, 2)
    except (ImportError, OSError, ValueError):
        return 0.0


def collect_health_status(
    *,
    max_ram_mb: float | None = None,
    backup_dir: str | None = None,
) -> dict[str, Any]:
    """Thu thập trạng thái SQLite, pool, RAM và số bản backup."""
    ram_limit = DEFAULT_MAX_RAM_MB if max_ram_mb is None else float(max_ram_mb)
    bdir = DEFAULT_BACKUP_DIR if backup_dir is None else backup_dir
    rss_mb = get_process_rss_mb()
    db_ok = False
    schema_ver = 0
    journal_mode = "unknown"
    db_error = ""
    try:
        st = get_pragma_status()
        schema_ver = int(st.get("user_version", 0))
        journal_mode = str(st.get("journal_mode", "unknown"))
        db_ok = schema_ver > 0
    except (sqlite3.Error, OSError) as exc:
        db_error = str(exc)

    backups = []
    if os.path.isdir(bdir):
        backups = sorted(f for f in os.listdir(bdir) if f.endswith((".db", ".tar.gz")))

    ram_ok = ram_limit <= 0 or rss_mb <= ram_limit
    healthy = bool(db_ok and ram_ok)
    return {
        "healthy": healthy,
        "db_ok": db_ok,
        "db_path": DB_PATH,
        "db_error": db_error,
        "schema_version": schema_ver,
        "journal_mode": journal_mode,
        "pool": get_pool_stats(),
        "rss_mb": rss_mb,
        "max_ram_mb": ram_limit,
        "ram_ok": ram_ok,
        "backup_count": len(backups),
        "latest_backup": backups[-1] if backups else "",
    }


def send_alert_webhook(message: str, webhook_url: str | None = None) -> bool:
    """Gửi cảnh báo ngắn tới Discord webhook nếu HEALTH_ALERT_WEBHOOK_URL được cấu hình."""
    url = DEFAULT_ALERT_WEBHOOK_URL if webhook_url is None else str(webhook_url).strip()
    if not url or not url.startswith(("https://", "http://")):
        return False
    payload = json.dumps({"content": str(message)[:1800]}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "LinhLungHealthMonitor/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return 200 <= int(getattr(resp, "status", 0)) < 300
    except (urllib.error.URLError, OSError, ValueError) as exc:
        _log.warning("[HEALTH] Không gửi được webhook cảnh báo: %s", exc)
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Healthcheck & backup định kỳ cho Linh Lung Bot")
    parser.add_argument("--check", action="store_true", help="Kiểm tra SQLite & RAM")
    parser.add_argument("--backup", action="store_true", help="Tạo bản backup định kỳ kèm retention")
    parser.add_argument("--keep-last", type=int, default=7)
    parser.add_argument("--max-age-days", type=int, default=14)
    args = parser.parse_args(argv)

    if args.backup:
        created = create_periodic_db_backup(
            DEFAULT_BACKUP_DIR,
            keep_last=args.keep_last,
            max_age_days=args.max_age_days,
        )
        if created:
            print(f"[BACKUP] OK: {created}")
            return 0
        send_alert_webhook("[Linh Lung Bot] Cảnh báo: Backup SQLite định kỳ thất bại.")
        print("[BACKUP] FAILED", file=sys.stderr)
        return 1

    status = collect_health_status()
    print(json.dumps(status, ensure_ascii=False))
    if not status["healthy"]:
        send_alert_webhook(
            f"[Linh Lung Bot] Cảnh báo healthcheck: db_ok={status['db_ok']}, "
            f"ram={status['rss_mb']}/{status['max_ram_mb']} MB, err={status['db_error']}"
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
