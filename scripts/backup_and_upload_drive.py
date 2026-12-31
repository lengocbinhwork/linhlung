import os
import sys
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
DRIVE_SUBFOLDER = "Backups ZIP"
EXCLUDE_DIRS = {"venv", "backups", "os_backups", "chat_logs", "__pycache__", ".git", ".mypy_cache", ".ruff_cache"}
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
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
try:  # thư viện Google là tuỳ chọn: thiếu nó chỉ mất chức năng upload, không được làm
    # hỏng `import scripts.backup_and_upload_drive` (test import-hygiene, CLI --help...).
    from googleapiclient.http import MediaFileUpload
except ImportError:  # pragma: no cover - môi trường tối giản
    MediaFileUpload = None  # type: ignore[assignment,misc]
from services import gdrive_sync
def should_skip(rel_path: str) -> bool:
    parts = rel_path.replace("\\", "/").split("/")
    if any(p in EXCLUDE_DIRS for p in parts[:-1]):
        return True
    name = parts[-1]
    if name in EXCLUDE_FILES or name.endswith(tuple(EXCLUDE_EXTS)):
        return True
    if name.endswith("_state.json"):
        return True
    if ".db" in name and (name.endswith(".db") or ".db-" in name or name.endswith(".db.bak")):
        return True
    return False
def create_source_zip() -> tuple[str, int, float]:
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
    size_mb = os.path.getsize(zip_path) / (1024 * 1024)
    return zip_path, count, size_mb
def upload_zip_to_drive(zip_path: str) -> tuple[str, str]:
    if not gdrive_sync.is_drive_configured():
        raise SystemExit("Chưa cấu hình Google Drive credentials hoặc GDRIVE_FOLDER_ID.")
    service = gdrive_sync.get_gdrive_service()
    folder_id = gdrive_sync._get_or_create_drive_folder(service, DRIVE_SUBFOLDER, gdrive_sync.GDRIVE_FOLDER_ID)
    fname = os.path.basename(zip_path)
    media = MediaFileUpload(zip_path, mimetype="application/zip", resumable=True)
    created = service.files().create(
        body={"name": fname, "parents": [folder_id]},
        media_body=media,
        fields="id,name,webViewLink",
    ).execute()
    return created.get("name", fname), created.get("webViewLink", "")
def main() -> None:
    print("=== 1. NEN MA NGUON SACH ===")
    zip_path, count, size_mb = create_source_zip()
    print(f"OK: {zip_path} ({count} file, {size_mb:.2f} MB)")
    print("=== 2. UPLOAD LEN GOOGLE DRIVE ===")
    name, link = upload_zip_to_drive(zip_path)
    print(f"DA UPLOAD: {name} -> thu muc '{DRIVE_SUBFOLDER}'")
    if link:
        print(f"LINK: {link}")
if __name__ == "__main__":
    main()
