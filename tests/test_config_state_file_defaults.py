"""Hồi quy: biến môi trường trạng thái để trống phải rơi về đường dẫn mặc định.

Trước đây ``os.getenv("HOLIDAY_STATE_FILE", default)`` trả về chuỗi rỗng khi
``.env`` khai báo ``HOLIDAY_STATE_FILE=``, khiến bot ghi/đọc nhầm file và gửi
lặp lời chúc lễ Tết hoặc nhắc lịch.
"""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import importlib
import os
import unittest
from unittest.mock import patch

import shared.config as config


class TestStateFileDefaults(unittest.TestCase):
    def test_empty_env_uses_default_paths(self):
        try:
            with patch.dict(
                os.environ,
                {"HOLIDAY_STATE_FILE": "", "REMINDER_STATE_FILE": ""},
            ):
                reloaded = importlib.reload(config)
                self.assertNotEqual(reloaded.HOLIDAY_STATE_FILE, "")
                self.assertNotEqual(reloaded.REMINDER_STATE_FILE, "")
                self.assertEqual(
                    reloaded.HOLIDAY_STATE_FILE,
                    os.path.join(reloaded.BASE_DIR, "holiday_sent.json"),
                )
                self.assertEqual(
                    reloaded.REMINDER_STATE_FILE,
                    os.path.join(reloaded.BASE_DIR, "reminder_sent.json"),
                )
        finally:
            importlib.reload(config)


if __name__ == "__main__":
    unittest.main()
