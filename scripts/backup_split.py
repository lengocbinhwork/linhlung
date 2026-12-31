"""Sao lưu mã nguồn và media tách biệt (không gắn cứng đường dẫn VPS)."""
from __future__ import annotations

import os
import zipfile
from datetime import datetime
from pathlib import Path

SKIP_DIRS = {"__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache", ".venv", "venv", "backups", "os_backups", "chat_logs", ".git"}
SKIP_FILES = {".env", "token.json", "gdrive_credentials_3.json", ".code_sync_state.json", ".data_sync_state.json", "reminder_sent.json", "holiday_sent.json"}
SKIP_SUFFIXES = {".pyc", ".pyo", ".log", ".zip", ".db", ".db-wal", ".db-shm", ".db-journal", ".bak"}


def get_base_dir() -> Path:
    env_dir = (os.getenv("BASE_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return Path(__file__).resolve().parents[1]


def create_split_backups(base_dir: Path | None = None, out_dir: Path | None = None) -> tuple[Path, Path | None]:
    root = (base_dir or get_base_dir()).resolve()
    backup_root = (out_dir or (root / "backups")).resolve()
    backup_root.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    source_zip = backup_root / f"source_{ts}.zip"
    media_dir = root / "custom_media"
    media_zip: Path | None = None

    with zipfile.ZipFile(source_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(root)
            if rel.parts and rel.parts[0] == "custom_media":
                continue
            if any(part in SKIP_DIRS for part in rel.parts):
                continue
            if p.name in SKIP_FILES or p.name.endswith("_state.json") or p.suffix in SKIP_SUFFIXES:
                continue
            zf.write(p, arcname=str(rel))

    if media_dir.exists():
        media_zip = backup_root / f"media_{ts}.zip"
        with zipfile.ZipFile(media_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(media_dir.rglob("*")):
                if p.is_file():
                    zf.write(p, arcname=str(p.relative_to(root)))

    return source_zip, media_zip


def main() -> None:
    src_zip, med_zip = create_split_backups()
    print(f"Created source backup: {src_zip}")
    if med_zip:
        print(f"Created media backup:  {med_zip}")
    else:
        print("Skipped media backup:  custom_media/ not found")


if __name__ == "__main__":
    main()
