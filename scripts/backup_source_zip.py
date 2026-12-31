import os
import zipfile
from datetime import datetime
from pathlib import Path


def _default_base_dir() -> Path:
    """Thư mục dự án: ưu tiên biến môi trường BASE_DIR, mặc định thư mục cha của scripts/."""
    env_dir = (os.getenv("BASE_DIR") or "").strip()
    return Path(env_dir).expanduser().resolve() if env_dir else Path(__file__).resolve().parents[1]


BASE_DIR = str(_default_base_dir())
_OUT_ENV = (os.getenv("BACKUP_OUT_DIR") or os.getenv("BACKUP_DIR") or "").strip()
OUT_DIR = str(
    (Path(_OUT_ENV).expanduser() if _OUT_ENV else Path(BASE_DIR) / "backups").resolve()
)
EXCLUDE_DIRS = {"venv", "backups", "os_backups", "chat_logs", "__pycache__", ".git", ".mypy_cache", ".ruff_cache"}
#: Bí mật + tệp trạng thái runtime. Trước đây thiếu 3 tên dưới nên gói bàn giao
#: chứa .code_sync_state.json, gdrive_credentials_3.json và các data/*_state.json
#: (state của Persistent View, mỗi máy một khác) — xem V6.1 mục 9.
EXCLUDE_FILES = {
    ".env",
    "token.json",
    "gdrive_credentials_3.json",
    "reminder_sent.json",
    "holiday_sent.json",
    ".code_sync_state.json",
    ".data_sync_state.json",
}
EXCLUDE_EXTS = {".pyc", ".pyo", ".zip", ".log", ".pem", ".key", ".db-wal", ".db-shm"}
def should_skip(rel_path: str) -> bool:
    parts = rel_path.replace("\\", "/").split("/")
    if any(p in EXCLUDE_DIRS for p in parts[:-1]):
        return True
    name = parts[-1]
    if name in EXCLUDE_FILES or name.endswith(tuple(EXCLUDE_EXTS)):
        return True
    # Tệp trạng thái runtime của bảng Persistent View (data/admin_panel_state.json, ...)
    if name.endswith("_state.json"):
        return True
    if ".db" in name and (name.endswith(".db") or ".db-" in name or name.endswith(".db.bak")):
        return True
    return False
def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = os.path.join(OUT_DIR, f"linhlung_bot_source_{ts}.zip")
    count = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(BASE_DIR):
            dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_DIRS)
            for fname in sorted(files):
                full_path = os.path.join(root, fname)
                rel_path = os.path.relpath(full_path, BASE_DIR)
                if should_skip(rel_path):
                    continue
                zf.write(full_path, arcname=rel_path)
                count += 1
        # Thư mục bind-mount bị prune khỏi os.walk, nhưng tệp .gitkeep phải có trong gói
        # để bản sao lưu/checkout giữ được thư mục rỗng (Docker tạo thư mục root-owned nếu thiếu).
        for keep_dir in ("backups", "chat_logs"):
            keep_file = os.path.join(BASE_DIR, keep_dir, ".gitkeep")
            if os.path.isfile(keep_file):
                zf.write(keep_file, arcname=f"{keep_dir}/.gitkeep")
                count += 1
    size_mb = os.path.getsize(zip_path) / (1024 * 1024)
    print(f"OK: {zip_path}")
    print(f"So file: {count} | Dung luong: {size_mb:.2f} MB")
if __name__ == "__main__":
    main()
