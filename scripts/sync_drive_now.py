import os
import sys
from pathlib import Path


def _default_base_dir() -> Path:
    """Thư mục dự án: ưu tiên biến môi trường BASE_DIR, mặc định thư mục cha của scripts/."""
    env_dir = (os.getenv("BASE_DIR") or "").strip()
    return Path(env_dir).expanduser().resolve() if env_dir else Path(__file__).resolve().parents[1]


BASE_DIR = str(_default_base_dir())
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
from services import gdrive_sync
def main() -> None:
    if not gdrive_sync.is_drive_configured():
        raise SystemExit("Chưa cấu hình Google Drive credentials hoặc GDRIVE_FOLDER_ID.")
    print("=== 1. DONG BO CODE (force=True) ===")
    ok, code_msg = gdrive_sync.sync_code_if_changed_sync(force=True)
    print(f"[{'OK' if ok else 'SKIP/ERR'}] {code_msg}")
    print("=== 2. DONG BO DATA + KNOWLEDGE + DB BACKUP ===")
    print(gdrive_sync.sync_data_files_to_drive_sync())
    print("=== 3. DONG BO LOG HOM NAY ===")
    print(gdrive_sync.upload_log_to_drive_sync())
if __name__ == "__main__":
    main()
