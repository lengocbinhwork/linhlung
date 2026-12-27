"""Cờ "bot đang chạy" dùng chung giữa tiến trình bot và dashboard.

Dashboard có endpoint phục hồi snapshot SQLite (``/api/admin/restore``). Ghi đè
tệp DB khi bot vẫn đang mở kết nối WAL sẽ làm hỏng dữ liệu, nên bot tạo một tệp
cờ ``bot_running.lock`` (JSON: pid, host, thời điểm bắt đầu) khi khởi động và
xóa nó khi thoát. Dashboard chỉ cho phép phục hồi khi cờ này không còn "sống",
hoặc khi quản trị viên bật chế độ bảo trì (``DASHBOARD_MAINTENANCE_MODE=1``).

Không phụ thuộc package nội bộ nào khác để tránh vòng import.
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
from datetime import datetime, timezone
from typing import Any

DEFAULT_LOCK_NAME = "bot_running.lock"
LOCK_FILE_ENV = "BOT_RUNNING_LOCK_FILE"
MAINTENANCE_ENV = "DASHBOARD_MAINTENANCE_MODE"
MAX_AGE_ENV = "BOT_LOCK_MAX_AGE_SEC"
HEARTBEAT_ENV = "BOT_LOCK_HEARTBEAT_SEC"
DEFAULT_MAX_AGE_SEC = 3600.0
DEFAULT_HEARTBEAT_SEC = 60.0

_HEARTBEAT_LOCK = threading.RLock()
_HEARTBEAT_STOP: threading.Event | None = None
_HEARTBEAT_THREAD: threading.Thread | None = None


def lock_path(db_path: str | None = None) -> str:
    """Đường dẫn tệp cờ: ưu tiên biến môi trường, sau đó cạnh tệp SQLite."""
    override = (os.environ.get(LOCK_FILE_ENV) or "").strip()
    if override:
        return override
    base = db_path or os.environ.get("DB_PATH") or ""
    directory = os.path.dirname(os.path.abspath(base)) if base else os.getcwd()
    return os.path.join(directory, DEFAULT_LOCK_NAME)


def maintenance_mode() -> bool:
    """Chế độ bảo trì cho phép phục hồi DB kể cả khi bot vẫn chạy."""
    return (os.environ.get(MAINTENANCE_ENV) or "").strip().lower() in {"1", "true", "yes", "on"}


def _hostname() -> str:
    try:
        return socket.gethostname()
    except OSError:  # pragma: no cover - rất hiếm
        return "unknown"


def _heartbeat_interval() -> float:
    raw = (os.environ.get(HEARTBEAT_ENV) or "").strip()
    try:
        val = float(raw)
    except ValueError:
        return DEFAULT_HEARTBEAT_SEC
    return val if val > 0 else DEFAULT_HEARTBEAT_SEC


def _heartbeat_loop(target: str, stop: threading.Event, interval: float) -> None:
    """Làm mới ``mtime`` tệp cờ định kỳ để dashboard ở container khác thấy bot còn sống."""
    while not stop.wait(interval):
        try:
            os.utime(target, None)
        except OSError:  # pragma: no cover - tệp bị xoá/thay thế
            return


def start_heartbeat(path: str | None = None) -> None:
    """Bật nhịp tim cho tệp cờ (idempotent; gọi lại sẽ thay nhịp cũ)."""
    global _HEARTBEAT_STOP, _HEARTBEAT_THREAD
    target = path or lock_path()
    with _HEARTBEAT_LOCK:
        stop_heartbeat()
        stop = threading.Event()
        thread = threading.Thread(
            target=_heartbeat_loop,
            args=(target, stop, _heartbeat_interval()),
            name="bot-lock-heartbeat",
            daemon=True,
        )
        _HEARTBEAT_STOP = stop
        _HEARTBEAT_THREAD = thread
        thread.start()


def stop_heartbeat() -> None:
    """Dừng nhịp tim (nếu có). Không xoá tệp cờ."""
    global _HEARTBEAT_STOP, _HEARTBEAT_THREAD
    with _HEARTBEAT_LOCK:
        stop, thread = _HEARTBEAT_STOP, _HEARTBEAT_THREAD
        _HEARTBEAT_STOP = None
        _HEARTBEAT_THREAD = None
    if stop is not None:
        stop.set()
    if thread is not None and thread.is_alive():
        thread.join(timeout=1.0)


def acquire(path: str | None = None) -> str:
    """Tạo tệp cờ cho tiến trình hiện tại và trả về đường dẫn."""
    target = path or lock_path()
    directory = os.path.dirname(os.path.abspath(target))
    if directory:
        os.makedirs(directory, exist_ok=True)
    payload = {
        "pid": os.getpid(),
        "host": _hostname(),
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    tmp = f"{target}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, target)
    # Không có heartbeat, sau MAX_AGE_SEC dashboard (container khác) coi bot đã dừng và
    # cho phép ghi đè DB đang mở -> hỏng dữ liệu. Xem V6.1 mục 6 (an toàn phục hồi).
    start_heartbeat(target)
    return target


def release(path: str | None = None) -> None:
    """Xóa tệp cờ (bỏ qua nếu không tồn tại)."""
    stop_heartbeat()
    target = path or lock_path()
    try:
        os.remove(target)
    except FileNotFoundError:
        return
    except OSError:
        return


def read(path: str | None = None) -> dict[str, Any] | None:
    """Đọc nội dung tệp cờ; trả ``None`` nếu không có hoặc không đọc được."""
    target = path or lock_path()
    try:
        with open(target, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":  # pragma: no cover - không hỗ trợ trên Windows
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:  # pragma: no cover - lỗi lạ từ hệ điều hành
        return True
    return True


def _max_age_sec() -> float:
    raw = (os.environ.get(MAX_AGE_ENV) or "").strip()
    try:
        val = float(raw)
    except ValueError:
        return DEFAULT_MAX_AGE_SEC
    return val if val > 0 else DEFAULT_MAX_AGE_SEC


def is_running(path: str | None = None) -> bool:
    """True nếu có tiến trình bot đang sở hữu tệp cờ.

    - Không có tệp: bot đã dừng.
    - Cùng máy: kiểm tra PID còn sống (cờ cũ do lần chạy trước để lại → coi là dừng).
    - Khác máy/container: dựa vào thời gian sửa tệp gần nhất (heartbeat khi khởi động,
      hết hạn sau ``BOT_LOCK_MAX_AGE_SEC`` giây, mặc định 1 giờ).
    """
    target = path or lock_path()
    try:
        stat = os.stat(target)
    except OSError:
        return False
    data = read(target) or {}
    host = str(data.get("host") or "")
    try:
        pid = int(data.get("pid") or 0)
    except (TypeError, ValueError):
        pid = 0
    if host == _hostname():
        return _pid_alive(pid)
    return (time.time() - stat.st_mtime) < _max_age_sec()
