"""Cô lập thư mục runtime khi chạy bộ test (PKG-01 — báo cáo V6.1).

Đặt ``LOG_DIR`` và ``BACKUP_DIR`` vào thư mục tạm *trước khi* bất kỳ module dự án
nào được import, để ``python -m unittest discover -s tests`` không sinh
``chat_logs/linhlung_bot.log`` hay ``backups/pre_v*.db`` trong cây mã nguồn.
Thư mục tạm được xoá khi tiến trình test kết thúc.
"""
from __future__ import annotations

import atexit
import os
import shutil
import tempfile

_TEST_RUNTIME_DIR = tempfile.mkdtemp(prefix="linhlung_test_runtime_")
os.environ["LOG_DIR"] = os.path.join(_TEST_RUNTIME_DIR, "chat_logs")
os.environ["BACKUP_DIR"] = os.path.join(_TEST_RUNTIME_DIR, "backups")
atexit.register(shutil.rmtree, _TEST_RUNTIME_DIR, ignore_errors=True)
