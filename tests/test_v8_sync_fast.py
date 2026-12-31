"""Hồi quy hiệu năng 3 lệnh đồng bộ Drive (ssynccode / ssyncknowledge / ssyncevents).

Khóa các nguyên nhân chậm/treo đã đo được:
- ssynccode không còn ép upload toàn bộ (force=True) mỗi lần bấm.
- ssyncevents chỉ upload file data có hash thay đổi (state .data_sync_state.json).
- Các lệnh đồng bộ không chạy chồng nhau: lệnh thứ 2 nhận thông báo ngay.
- HTTP Drive có timeout hữu hạn + khóa IO tuần tự hóa client dùng chung.
- Bảng admin sửa tin "đang suy nghĩ" thay vì để placeholder treo.
"""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from services import gdrive_sync

ROOT = Path(__file__).resolve().parents[1]


class TestSyncSpeedFixes(unittest.TestCase):
    def test_ssynccode_chi_upload_file_thay_doi(self):
        src = (ROOT / "core" / "commands.py").read_text(encoding="utf-8")
        start = src.index('if low_cmd == "ssynccode":')
        block = src[start:start + 500]
        self.assertIn("sync_code_if_changed_sync, False", block)
        self.assertNotIn("sync_code_if_changed_sync, True", block)

    def test_sync_lock_chan_ba_lenh_chay_chong_nhau(self):
        self.assertTrue(gdrive_sync._SYNC_LOCK.acquire(blocking=False))
        try:
            ok, msg = gdrive_sync.sync_code_if_changed_sync(False)
            self.assertFalse(ok)
            self.assertIn("Đang có tiến trình đồng bộ", msg)
            self.assertIn("Đang có tiến trình đồng bộ", gdrive_sync.sync_knowledge_to_drive_sync())
            self.assertIn("Đang có tiến trình đồng bộ", gdrive_sync.sync_data_files_to_drive_sync())
        finally:
            gdrive_sync._SYNC_LOCK.release()
        # Sau khi nhả khóa, không bị kẹt trạng thái bận.
        self.assertFalse(gdrive_sync._SYNC_LOCK.locked())

    def test_data_hash_gate_chi_upload_file_doi(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir()
            (data_dir / "a.json").write_text("{}\n", encoding="utf-8")
            (data_dir / "b.json").write_text("{}\n", encoding="utf-8")
            state_path = os.path.join(tmp, ".data_sync_state.json")
            uploaded: list[str] = []
            upload_parents: list[tuple[str, str | None]] = []

            def _fake_upload(fpath, fname, mimetype="text/plain", parent_folder_id=None):
                uploaded.append(fname)
                upload_parents.append((fname, parent_folder_id))
                return True, f"ok:{fname}"

            with (
                patch.object(gdrive_sync, "is_drive_configured", return_value=True),
                patch.object(gdrive_sync, "get_gdrive_service", return_value=object()),
                patch.object(gdrive_sync, "_ensure_drive_folder_path", return_value="DATA_DIR_ID"),
                patch.object(gdrive_sync, "BASE_DIR", tmp),
                patch.object(gdrive_sync, "DATA_SYNC_FILES", ["data/a.json", "data/b.json"]),
                patch.object(gdrive_sync, "DATA_SYNC_STATE_FILE", state_path),
                patch.object(gdrive_sync, "export_knowledge_snapshot", lambda *a, **k: "(snap)"),
                patch.object(gdrive_sync, "sync_db_backup_to_drive_sync", return_value="db ok"),
                patch.object(gdrive_sync, "upload_or_update_drive_file", side_effect=_fake_upload),
            ):
                msg1 = gdrive_sync.sync_data_files_to_drive_sync()
                self.assertEqual(sorted(uploaded), ["a.json", "b.json"])
                self.assertTrue(upload_parents)
                self.assertEqual({parent for _, parent in upload_parents}, {"DATA_DIR_ID"})
                self.assertIn("Đã đồng bộ data", msg1)
                self.assertTrue(os.path.isfile(state_path))

                uploaded.clear()
                msg2 = gdrive_sync.sync_data_files_to_drive_sync()
                self.assertEqual(uploaded, [])
                self.assertIn("2 tệp không đổi, bỏ qua", msg2)

                (data_dir / "a.json").write_text('{"x": 1}\n', encoding="utf-8")
                uploaded.clear()
                gdrive_sync.sync_data_files_to_drive_sync()
                self.assertEqual(uploaded, ["a.json"])

    def test_sync_db_backup_loi_tao_thu_muc_tra_chuoi_khong_raise(self):
        upload_mock = MagicMock()
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.object(gdrive_sync, "is_drive_configured", return_value=True),
                patch.object(gdrive_sync, "DATA_DIR", tmp),
                patch.object(gdrive_sync, "create_db_backup", return_value=True),
                patch.object(gdrive_sync, "get_gdrive_service", return_value=object()),
                patch.object(gdrive_sync, "_ensure_drive_folder_path", side_effect=OSError("disk full")),
                patch.object(gdrive_sync, "upload_or_update_drive_file", upload_mock),
            ):
                msg = gdrive_sync.sync_db_backup_to_drive_sync()
        self.assertIn("Lỗi tạo thư mục backup trên Drive", msg)
        self.assertIn("disk full", msg)
        upload_mock.assert_not_called()

    def test_sync_knowledge_loi_tao_thu_muc_data_tra_chuoi_khong_raise(self):
        upload_mock = MagicMock()
        with (
            patch.object(gdrive_sync, "is_drive_configured", return_value=True),
            patch.object(gdrive_sync, "export_knowledge_snapshot", lambda *a, **k: "(snap)"),
            patch.object(gdrive_sync, "get_gdrive_service", return_value=object()),
            patch.object(gdrive_sync, "_ensure_drive_folder_path", side_effect=RuntimeError("boom")),
            patch.object(gdrive_sync, "upload_or_update_drive_file", upload_mock),
        ):
            msg = gdrive_sync._sync_knowledge_to_drive_sync_locked()
        self.assertIn("Lỗi tạo thư mục data trên Drive", msg)
        self.assertIn("boom", msg)
        upload_mock.assert_not_called()

    def test_data_sync_state_file_bi_chan_upload(self):
        self.assertIn(".data_sync_state.json", gdrive_sync.FORBIDDEN_UPLOAD_NAMES)

    def test_drive_co_timeout_va_khoa_io(self):
        src = Path(gdrive_sync.__file__).read_text(encoding="utf-8")
        self.assertIn("httplib2.Http(timeout=_DRIVE_HTTP_TIMEOUT_SEC)", src)
        self.assertIn("_DRIVE_IO_LOCK", src)
        self.assertIn("_SYNC_LOCK.acquire(blocking=False)", src)

    def test_admin_panel_sua_placeholder_thinking(self):
        src = (ROOT / "core" / "admin_panel.py").read_text(encoding="utf-8")
        start = src.index("class _FollowupChannel:")
        block = src[start:start + 700]
        self.assertIn("_edit_ephemeral(self._interaction", block)
        self.assertIn("followup.send", block)


if __name__ == "__main__":
    unittest.main()
