"""Thiết lập logging chuẩn (UTF-8, TimedRotatingFileHandler) cho Linh Lung Bot."""

import logging
import os
from logging.handlers import TimedRotatingFileHandler

LOG_DIR = os.getenv("LOG_DIR", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "chat_logs"))

_CONFIGURED = False
_LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"


def configure_logging(level: str | None = None) -> logging.Logger:
    """Khởi tạo root logger một lần với console + rotating file log (UTF-8)."""
    global _CONFIGURED
    root = logging.getLogger("linhlung")
    lvl_name = str(level or os.getenv("LOG_LEVEL") or "INFO").strip().upper()
    lvl = getattr(logging, lvl_name, logging.INFO)
    root.setLevel(lvl)

    if _CONFIGURED:
        return root

    formatter = logging.Formatter(_LOG_FORMAT, datefmt="%Y-%m-%d %H:%M:%S")

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    root.addHandler(stream_handler)

    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        log_file = os.path.join(LOG_DIR, "linhlung_bot.log")
        file_handler = TimedRotatingFileHandler(
            log_file,
            when="midnight",
            interval=1,
            backupCount=14,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    except OSError as exc:
        root.warning("Không thể mở file log tại %s: %s", LOG_DIR, exc)

    _CONFIGURED = True
    return root


def get_logger(name: str = "linhlung") -> logging.Logger:
    """Lấy logger con đã gắn cấu hình chuẩn."""
    configure_logging()
    return logging.getLogger(name if name.startswith("linhlung") else f"linhlung.{name}")
