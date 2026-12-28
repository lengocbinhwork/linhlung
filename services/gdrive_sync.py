from shared.logger_setup import get_logger
_log = get_logger("gdrive_sync")

import asyncio
import glob
import hashlib
import io
import json
import os
import threading
from datetime import timedelta
from pathlib import Path

try:
    import httplib2
    from google_auth_httplib2 import AuthorizedHttp
    from google.auth.transport.requests import Request
    from google.oauth2 import service_account
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload
except ImportError:
    httplib2 = None  # type: ignore[assignment]
    AuthorizedHttp = None  # type: ignore[assignment,misc]
    Request = None  # type: ignore[assignment,misc]
    service_account = None  # type: ignore[assignment]
    Credentials = None  # type: ignore[assignment,misc]
    build = None
    MediaFileUpload = None
    MediaIoBaseDownload = None

from shared.errors import JSON_ERRORS

from shared.config import (
    BASE_DIR,
    CODE_SYNC_STATE_FILE,
    CODE_WATCH_FILES,
    DATA_SYNC_STATE_FILE,
    CODE_WATCH_INTERVAL_SEC,
    DATA_DIR,
    DATA_SYNC_FILES,
    DB_PATH,
    DRIVE_UPLOAD_INTERVAL_SEC,
    FORBIDDEN_UPLOAD_NAMES,
    GDRIVE_AUTH_MODE,
    GDRIVE_CREDENTIALS_FILE,
    GDRIVE_FOLDER_ID,
    GDRIVE_OAUTH_TOKEN_FILE,
    KNOWLEDGE_SNAPSHOT_FILE,
    LOG_DIR,
    RESTORE_LOG_DAYS,
)
from services.db_core import create_db_backup
from shared.runtime_hooks import export_knowledge_snapshot
from services.utils import get_today_log_path, vn_now, write_daily_log

try:
    from google.auth.exceptions import GoogleAuthError
    from googleapiclient.errors import HttpError
except ImportError:  # pragma: no cover - thiếu thư viện Google
    GoogleAuthError = None  # type: ignore[assignment,misc]
    HttpError = None

#: Lỗi Google Drive/Auth + I/O tệp cục bộ khi upload/download.
_DRIVE_ERRORS: tuple[type[BaseException], ...] = tuple(
    t for t in (HttpError, GoogleAuthError, OSError, ValueError, RuntimeError) if t is not None
)

GDRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.file"]
_GDRIVE_SERVICE = None
_GDRIVE_LOCK = threading.Lock()

#: Timeout HTTP (giây) cho mọi request Google Drive — không để luồng treo vô hạn khi mạng nghẽn.
_DRIVE_HTTP_TIMEOUT_SEC = int(os.getenv("GDRIVE_HTTP_TIMEOUT_SEC", "45"))
#: Khóa tuần tự hóa thao tác Drive trên client httplib2 dùng chung (httplib2 không thread-safe).
_DRIVE_IO_LOCK = threading.RLock()
#: Khóa chống nhiều lệnh đồng bộ chạy chồng nhau (người dùng bấm liên tiếp / loop nền).
_SYNC_LOCK = threading.Lock()
_SYNC_BUSY_MSG = "⏳ Đang có tiến trình đồng bộ Drive khác chạy, vui lòng thử lại sau ít phút."


def _is_forbidden_upload(filepath: str, drive_filename: str = "") -> bool:
    base_local = os.path.basename(os.path.abspath(filepath)).lower()
    base_drive = os.path.basename(drive_filename or filepath).lower()
    for name in (base_local, base_drive):
        if name in FORBIDDEN_UPLOAD_NAMES:
            return True
        if name.endswith((".env", ".key", ".pem")) or "credentials" in name or "secret" in name or name == "token.json":
            return True
    # Không cho phép upload trực tiếp file DB gốc đang mở WAL (chỉ upload file backup sạch)
    if os.path.abspath(filepath) == os.path.abspath(DB_PATH):
        return True
    return False


def _has_valid_folder_id() -> bool:
    return bool(GDRIVE_FOLDER_ID and not str(GDRIVE_FOLDER_ID).strip().startswith("YOUR_"))


def _resolve_auth_method() -> str | None:
    if build is None or not _has_valid_folder_id():
        return None
    has_oauth = bool(GDRIVE_OAUTH_TOKEN_FILE and os.path.exists(GDRIVE_OAUTH_TOKEN_FILE))
    has_sa = bool(GDRIVE_CREDENTIALS_FILE and os.path.exists(GDRIVE_CREDENTIALS_FILE))
    mode = (GDRIVE_AUTH_MODE or "auto").strip().lower()
    if mode == "oauth":
        return "oauth" if has_oauth else None
    if mode == "service_account":
        return "service_account" if has_sa else None
    if has_oauth:
        return "oauth"
    if has_sa:
        return "service_account"
    return None


def is_drive_configured() -> bool:
    return _resolve_auth_method() is not None


def _build_drive_service(creds):
    """Tạo client Drive có timeout HTTP hữu hạn; fallback khi thiếu httplib2/AuthorizedHttp."""
    if httplib2 is not None and AuthorizedHttp is not None:
        auth_http = AuthorizedHttp(creds, http=httplib2.Http(timeout=_DRIVE_HTTP_TIMEOUT_SEC))
        return build("drive", "v3", http=auth_http, cache_discovery=False)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def get_gdrive_service(force_refresh: bool = False):
    global _GDRIVE_SERVICE
    if build is None:
        raise RuntimeError("Thiếu thư viện google-api-python-client / google-auth.")
    with _GDRIVE_LOCK:
        if force_refresh:
            with _GDRIVE_FOLDER_LOCK:
                _FOLDER_ID_CACHE.clear()
        method = _resolve_auth_method()
        if method == "oauth":
            token_path = Path(GDRIVE_OAUTH_TOKEN_FILE)
            creds = Credentials.from_authorized_user_file(str(token_path), GDRIVE_SCOPES)
            if not creds.valid:
                if creds.refresh_token:
                    creds.refresh(Request())
                    tmp_tok = f"{token_path}.tmp"
                    with open(tmp_tok, "w", encoding="utf-8") as tf:
                        tf.write(creds.to_json())
                    os.replace(tmp_tok, str(token_path))
                    force_refresh = True
                else:
                    _GDRIVE_SERVICE = None
                    raise RuntimeError("Token OAuth đã hết hạn và không có refresh_token.")
            if _GDRIVE_SERVICE is None or force_refresh:
                _GDRIVE_SERVICE = _build_drive_service(creds)
            return _GDRIVE_SERVICE
        if method == "service_account":
            if _GDRIVE_SERVICE is None or force_refresh:
                creds = service_account.Credentials.from_service_account_file(
                    GDRIVE_CREDENTIALS_FILE,
                    scopes=GDRIVE_SCOPES,
                )
                _GDRIVE_SERVICE = _build_drive_service(creds)
            return _GDRIVE_SERVICE
        _GDRIVE_SERVICE = None
        raise RuntimeError("Chưa cấu hình xác thực Google Drive hợp lệ.")


_DRIVE_CODE_ROOT_FOLDER = "Linh Lung Bot"
_DRIVE_FOLDER_MIME = "application/vnd.google-apps.folder"
_FOLDER_ID_CACHE: dict[tuple[str, str], str] = {}
_GDRIVE_FOLDER_LOCK = threading.Lock()


def _get_or_create_drive_folder(service, folder_name: str, parent_id: str) -> str:
    """Tìm hoặc tạo mới thư mục con trên Google Drive (an toàn luồng, có cache trong RAM)."""
    if not parent_id or not folder_name:
        raise ValueError("Thiếu parent_id hoặc folder_name khi tạo thư mục Google Drive.")
    with _DRIVE_IO_LOCK:
        return _get_or_create_drive_folder_locked(service, folder_name, parent_id)


def _get_or_create_drive_folder_locked(service, folder_name: str, parent_id: str) -> str:
    key = (parent_id, folder_name)
    with _GDRIVE_FOLDER_LOCK:
        cached = _FOLDER_ID_CACHE.get(key)
        if cached:
            return cached
        safe_name = folder_name.replace("\\", "\\\\").replace("'", "\\'")
        safe_parent = str(parent_id).replace("\\", "\\\\").replace("'", "\\'")
        query = (
            f"name = '{safe_name}' and mimeType = '{_DRIVE_FOLDER_MIME}' "
            f"and '{safe_parent}' in parents and trashed = false"
        )
        files = (
            service.files()
            .list(q=query, fields="files(id, name)", supportsAllDrives=True, includeItemsFromAllDrives=True)
            .execute()
            .get("files", [])
        )
        if files:
            fid = str(files[0]["id"])
            _FOLDER_ID_CACHE[key] = fid
            return fid
        created = (
            service.files()
            .create(
                body={"name": folder_name, "mimeType": _DRIVE_FOLDER_MIME, "parents": [parent_id]},
                fields="id",
                supportsAllDrives=True,
            )
            .execute()
        )
        fid = str(created["id"])
        _FOLDER_ID_CACHE[key] = fid
        _log.info("%s", f"[GDRIVE-FOLDER] Đã tạo thư mục '{folder_name}' trong parent={parent_id}")
        return fid


def upload_or_update_drive_file(
    filepath: str,
    drive_filename: str,
    mimetype: str = "text/plain",
    parent_folder_id: str | None = None,
) -> tuple[bool, str]:
    with _DRIVE_IO_LOCK:
        return _upload_or_update_drive_file_locked(filepath, drive_filename, mimetype, parent_folder_id)


def _upload_or_update_drive_file_locked(
    filepath: str,
    drive_filename: str,
    mimetype: str = "text/plain",
    parent_folder_id: str | None = None,
) -> tuple[bool, str]:
    if _is_forbidden_upload(filepath, drive_filename):
        return False, f"Từ chối upload tệp nhạy cảm hoặc DB đang mở WAL: {drive_filename}"
    if not is_drive_configured():
        return False, "Chưa cấu hình Google Drive credentials hoặc GDRIVE_FOLDER_ID."
    if not os.path.exists(filepath):
        return False, f"Không tìm thấy tệp {filepath}"
    target_parent = parent_folder_id or GDRIVE_FOLDER_ID
    try:
        service = get_gdrive_service()
        safe_name = drive_filename.replace("\\", "\\\\").replace("'", "\\'")
        query = f"name = '{safe_name}' and '{target_parent}' in parents and trashed = false"
        files = (
            service.files()
            .list(q=query, fields="files(id, name)", supportsAllDrives=True, includeItemsFromAllDrives=True)
            .execute()
            .get("files", [])
        )
        media = MediaFileUpload(filepath, mimetype=mimetype, resumable=True)
        if files:
            service.files().update(fileId=files[0]["id"], media_body=media, supportsAllDrives=True).execute()
            return True, f"Đã cập nhật trên Drive: {drive_filename}"
        service.files().create(
            body={"name": drive_filename, "parents": [target_parent]},
            media_body=media,
            fields="id",
            supportsAllDrives=True,
        ).execute()
        return True, f"Đã tải mới lên Drive: {drive_filename}"
    except _DRIVE_ERRORS as e:
        try:
            get_gdrive_service(force_refresh=True)
        except _DRIVE_ERRORS as re_exc:
            _log.info("%s", f'[GDRIVE-REFRESH] Không làm mới được kết nối: {re_exc}')
        return False, f"Lỗi Drive ({drive_filename}): {e}"


def download_drive_file_if_exists(drive_filename: str, local_filepath: str, parent_folder_id: str | None = None) -> bool:
    with _DRIVE_IO_LOCK:
        return _download_drive_file_if_exists_locked(drive_filename, local_filepath, parent_folder_id=parent_folder_id)


def _ensure_drive_folder_path(service, folder_parts: list[str] | tuple[str, ...]) -> str:
    parent_id = _get_or_create_drive_folder(service, _DRIVE_CODE_ROOT_FOLDER, GDRIVE_FOLDER_ID)
    for seg in folder_parts:
        clean_seg = (seg or "").strip()
        if not clean_seg:
            continue
        parent_id = _get_or_create_drive_folder(service, clean_seg, parent_id)
    return parent_id


def _download_drive_file_if_exists_locked(drive_filename: str, local_filepath: str, parent_folder_id: str | None = None) -> bool:
    if not is_drive_configured():
        return False
    try:
        service = get_gdrive_service()
        safe_name = drive_filename.replace("\\", "\\\\").replace("'", "\\'")
        target_parent = parent_folder_id or GDRIVE_FOLDER_ID
        query = f"name = '{safe_name}' and '{target_parent}' in parents and trashed = false"
        files = (
            service.files()
            .list(q=query, fields="files(id, name)", supportsAllDrives=True, includeItemsFromAllDrives=True)
            .execute()
            .get("files", [])
        )
        if not files:
            return False
        req = service.files().get_media(fileId=files[0]["id"], supportsAllDrives=True)
        os.makedirs(os.path.dirname(os.path.abspath(local_filepath)), exist_ok=True)
        fh = io.BytesIO()
        dl = MediaIoBaseDownload(fh, req)
        done = False
        while not done:
            _, done = dl.next_chunk()
        with open(local_filepath, "wb") as f:
            f.write(fh.getvalue())
        return True
    except _DRIVE_ERRORS as e:
        _log.info("%s", f'[GDRIVE-RESTORE] Không tải được {drive_filename}: {e}')
        return False


def restore_missing_logs_from_drive_sync() -> int:
    if not is_drive_configured():
        return 0
    os.makedirs(LOG_DIR, exist_ok=True)
    restored = 0
    now = vn_now()
    logs_folder_id: str | None = None
    try:
        logs_folder_id = _ensure_drive_folder_path(get_gdrive_service(), ("chat_logs",))
    except _DRIVE_ERRORS:
        logs_folder_id = None
    for offset in range(RESTORE_LOG_DAYS):
        fname = f"chat_log_{(now - timedelta(days=offset)).strftime('%Y-%m-%d')}.txt"
        lpath = os.path.join(LOG_DIR, fname)
        if os.path.exists(lpath):
            continue
        if logs_folder_id and download_drive_file_if_exists(fname, lpath, parent_folder_id=logs_folder_id):
            restored += 1
        elif download_drive_file_if_exists(fname, lpath):
            restored += 1
    return restored


def upload_log_to_drive_sync() -> str:
    if not is_drive_configured():
        return "Chưa cấu hình Google Drive."
    fpath, fname = get_today_log_path()
    if not os.path.exists(fpath):
        write_daily_log("SYSTEM", "Khởi tạo tệp nhật ký ngày mới.", tag="SYS")
    try:
        logs_folder_id = _ensure_drive_folder_path(get_gdrive_service(), ("chat_logs",))
    except _DRIVE_ERRORS as e:
        return f"Lỗi tạo thư mục chat_logs trên Drive: {e}"
    _, msg = upload_or_update_drive_file(fpath, fname, mimetype="text/plain", parent_folder_id=logs_folder_id)
    return msg


def upload_historical_logs_to_drive_sync() -> int:
    if not is_drive_configured():
        return 0
    try:
        logs_folder_id = _ensure_drive_folder_path(get_gdrive_service(), ("chat_logs",))
    except _DRIVE_ERRORS:
        return 0
    _, today_fname = get_today_log_path()
    uploaded = 0
    for fpath in sorted(glob.glob(os.path.join(LOG_DIR, "chat_log_*.txt"))):
        fname = os.path.basename(fpath)
        if fname == today_fname:
            continue
        ok, _ = upload_or_update_drive_file(fpath, fname, mimetype="text/plain", parent_folder_id=logs_folder_id)
        if ok:
            uploaded += 1
    return uploaded


def sync_db_backup_to_drive_sync() -> str:
    if not is_drive_configured():
        return "Chưa cấu hình Google Drive."
    tmp_backup = os.path.join(DATA_DIR, "linhlung_memory_backup.db")
    try:
        if not create_db_backup(tmp_backup):
            return "Không tạo được bản sao SQLite sạch để upload."
        try:
            backups_folder_id = _ensure_drive_folder_path(get_gdrive_service(), ())
        except _DRIVE_ERRORS as e:
            return f"Lỗi tạo thư mục backup trên Drive: {e}"
        _, msg = upload_or_update_drive_file(
            tmp_backup,
            "linhlung_memory.db",
            mimetype="application/x-sqlite3",
            parent_folder_id=backups_folder_id,
        )
        return msg
    finally:
        if os.path.exists(tmp_backup):
            try:
                os.remove(tmp_backup)
            except OSError as _oe:
                _log.info("%s", f'[GDRIVE] Không thể xóa file backup tạm {tmp_backup}: {_oe}')


def sync_knowledge_to_drive_sync() -> str:
    if not _SYNC_LOCK.acquire(blocking=False):
        return _SYNC_BUSY_MSG
    try:
        return _sync_knowledge_to_drive_sync_locked()
    finally:
        _SYNC_LOCK.release()


def _sync_knowledge_to_drive_sync_locked() -> str:
    if not is_drive_configured():
        return "Chưa cấu hình Google Drive."
    snap_path = export_knowledge_snapshot(KNOWLEDGE_SNAPSHOT_FILE)
    try:
        data_folder_id = _ensure_drive_folder_path(get_gdrive_service(), ("data",))
    except _DRIVE_ERRORS as e:
        return f"Lỗi tạo thư mục data trên Drive: {e}"
    _, msg_snap = upload_or_update_drive_file(
        snap_path,
        os.path.basename(snap_path),
        mimetype="application/json",
        parent_folder_id=data_folder_id,
    )
    msg_db = sync_db_backup_to_drive_sync()
    return f"{msg_snap} | {msg_db}"


def sync_data_files_to_drive_sync() -> str:
    if not _SYNC_LOCK.acquire(blocking=False):
        return _SYNC_BUSY_MSG
    try:
        return _sync_data_files_to_drive_sync_locked()
    finally:
        _SYNC_LOCK.release()


def _sync_data_files_to_drive_sync_locked() -> str:
    if not is_drive_configured():
        return "Chưa cấu hình Google Drive."
    export_knowledge_snapshot(KNOWLEDGE_SNAPSHOT_FILE)
    old_hashes = _load_synced_hashes(DATA_SYNC_STATE_FILE)
    new_hashes = dict(old_hashes)
    ok_list, err_list = [], []
    skipped = 0
    pending_data: list[tuple[str, str, str]] = []
    for rel_path in DATA_SYNC_FILES:
        fpath = os.path.join(BASE_DIR, rel_path)
        if not os.path.exists(fpath):
            continue
        cur_hash = compute_file_sha256(fpath)
        if old_hashes.get(rel_path) == cur_hash:
            skipped += 1
            continue
        pending_data.append((rel_path, fpath, cur_hash))

    if pending_data:
        try:
            service = get_gdrive_service()
        except _DRIVE_ERRORS as e:
            err_list.append(f"Lỗi kết nối Drive: {e}")
            pending_data = []
        for rel_path, fpath, cur_hash in pending_data:
            parts = [seg for seg in rel_path.replace("\\", "/").split("/") if seg]
            try:
                target_parent = _ensure_drive_folder_path(service, parts[:-1])
            except _DRIVE_ERRORS as e:
                err_list.append(f"Lỗi tạo thư mục cho {rel_path}: {e}")
                continue
            ok, msg = upload_or_update_drive_file(
                fpath,
                parts[-1],
                mimetype="application/json",
                parent_folder_id=target_parent,
            )
            if ok:
                ok_list.append(rel_path)
                new_hashes[rel_path] = cur_hash
            else:
                err_list.append(msg)
    if ok_list:
        _save_synced_hashes(DATA_SYNC_STATE_FILE, new_hashes)
    db_msg = sync_db_backup_to_drive_sync()
    summary = f"Đã đồng bộ data: {', '.join(ok_list) or 'không có'}"
    if skipped:
        summary += f" ({skipped} tệp không đổi, bỏ qua)"
    if err_list:
        summary += f" | Lỗi: {'; '.join(err_list)}"
    return f"{summary} | {db_msg}"


def compute_file_sha256(filepath: str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_synced_hashes(state_file: str) -> dict[str, str]:
    if not os.path.exists(state_file):
        return {}
    try:
        with open(state_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("files"), dict):
            return {str(k): str(v) for k, v in data["files"].items()}
        return {}
    except JSON_ERRORS:
        return {}


def _save_synced_hashes(state_file: str, file_hashes: dict[str, str]) -> None:
    try:
        tmp_state = f"{state_file}.tmp"
        with open(tmp_state, "w", encoding="utf-8") as f:
            json.dump(
                {"synced_at": vn_now().strftime("%Y-%m-%d %H:%M:%S"), "files": file_hashes},
                f,
                ensure_ascii=False,
                indent=2,
            )
        os.replace(tmp_state, state_file)
    except (OSError, ValueError, TypeError) as e:
        _log.warning("%s", f'[GDRIVE-STATE] Lỗi lưu trạng thái hash: {e}')


def load_last_synced_file_hashes() -> dict[str, str]:
    return _load_synced_hashes(CODE_SYNC_STATE_FILE)


def save_last_synced_file_hashes(file_hashes: dict[str, str]) -> None:
    _save_synced_hashes(CODE_SYNC_STATE_FILE, file_hashes)


def sync_code_if_changed_sync(force: bool = False) -> tuple[bool, str]:
    if not _SYNC_LOCK.acquire(blocking=False):
        return False, _SYNC_BUSY_MSG
    try:
        return _sync_code_if_changed_sync_locked(force)
    finally:
        _SYNC_LOCK.release()


def _sync_code_if_changed_sync_locked(force: bool = False) -> tuple[bool, str]:
    if not is_drive_configured():
        return False, "Chưa cấu hình Google Drive credentials hoặc GDRIVE_FOLDER_ID."
    try:
        old_hashes = load_last_synced_file_hashes()
        new_hashes = dict(old_hashes)
        uploaded: list[str] = []
        errors: list[str] = []

        pending_files: list[tuple[str, str, str]] = []
        for rel_name in CODE_WATCH_FILES:
            fpath = os.path.join(BASE_DIR, rel_name)
            if not os.path.exists(fpath) or _is_forbidden_upload(fpath, rel_name):
                continue
            # Bỏ qua 4 tệp __init__.py rỗng khi đồng bộ lên Google Drive
            if os.path.basename(rel_name) == "__init__.py" and os.path.getsize(fpath) == 0:
                continue
            cur_hash = compute_file_sha256(fpath)
            if not force and old_hashes.get(rel_name) == cur_hash:
                continue
            pending_files.append((rel_name, fpath, cur_hash))

        if not pending_files:
            return False, "Tất cả file code đều không có thay đổi mới."

        service = get_gdrive_service()
        code_root_id = _get_or_create_drive_folder(service, _DRIVE_CODE_ROOT_FOLDER, GDRIVE_FOLDER_ID)

        for rel_name, fpath, cur_hash in pending_files:
            parts = [seg for seg in rel_name.replace("\\", "/").split("/") if seg]
            target_parent = code_root_id
            for folder_seg in parts[:-1]:
                target_parent = _get_or_create_drive_folder(service, folder_seg, target_parent)
            drive_fname = parts[-1]
            ok, msg = upload_or_update_drive_file(
                fpath,
                drive_fname,
                mimetype="text/x-python",
                parent_folder_id=target_parent,
            )
            if ok:
                new_hashes[rel_name] = cur_hash
                uploaded.append(rel_name)
            else:
                errors.append(msg)

        if not uploaded and not errors:
            return False, "Tất cả file code đều không có thay đổi mới."
        if uploaded:
            save_last_synced_file_hashes(new_hashes)
            joined = ", ".join(uploaded)
            write_daily_log("SYSTEM", f"Tự động đồng bộ các file code ({joined}) lên Google Drive.", tag="SYS")
            if errors:
                return True, f"Đã đồng bộ: {joined} | Lỗi: {'; '.join(errors)}"
            return True, f"Đã đồng bộ lên Drive: {joined}"
        return False, "; ".join(errors)
    except _DRIVE_ERRORS as e:
        return False, f"Lỗi kiểm tra/đồng bộ code: {e}"


async def drive_sync_loop(bot):
    await bot.wait_until_ready()
    while not bot.is_closed():
        await asyncio.sleep(DRIVE_UPLOAD_INTERVAL_SEC)
        try:
            await asyncio.to_thread(upload_log_to_drive_sync)
            await asyncio.to_thread(upload_historical_logs_to_drive_sync)
            await asyncio.to_thread(sync_data_files_to_drive_sync)
        except Exception as e:
            _log.info("%s", f'[GDRIVE-LOG] Lỗi vòng lặp đồng bộ: {e}')


async def code_watch_loop(bot):
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            await asyncio.to_thread(sync_code_if_changed_sync, False)
        except Exception as e:
            _log.info("%s", f'[GDRIVE-CODE] Lỗi vòng lặp theo dõi code: {e}')
        await asyncio.sleep(CODE_WATCH_INTERVAL_SEC)
