from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from services import gdrive_sync


class _FakeFilesResource:
    def __init__(self):
        self.created = []
        self.next_id = 100

    def list(self, **kwargs):
        mock = MagicMock()
        mock.execute.return_value = {"files": []}
        return mock

    def create(self, **kwargs):
        body = kwargs.get("body", {})
        self.next_id += 1
        fid = f"id_{self.next_id}"
        self.created.append({"id": fid, "name": body.get("name"), "mimeType": body.get("mimeType"), "parents": body.get("parents")})
        mock = MagicMock()
        mock.execute.return_value = {"id": fid}
        return mock


class TestGDriveFolderSync(unittest.TestCase):
    def setUp(self):
        gdrive_sync._FOLDER_ID_CACHE.clear()

    def test_creates_linh_lung_bot_then_subfolders_and_skips_empty_init(self):
        fake_files = _FakeFilesResource()
        fake_service = MagicMock()
        fake_service.files.return_value = fake_files

        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "main.py").write_text("print('hi')\n", encoding="utf-8")
            core_dir = Path(tmp, "core")
            core_dir.mkdir()
            Path(core_dir, "__init__.py").write_text("", encoding="utf-8")
            Path(core_dir, "bot.py").write_text("x = 1\n", encoding="utf-8")

            uploaded_calls = []

            def _fake_upload(fpath, fname, mimetype="text/plain", parent_folder_id=None):
                uploaded_calls.append((fname, parent_folder_id))
                return True, f"ok:{fname}"

            with (
                patch.object(gdrive_sync, "is_drive_configured", return_value=True),
                patch.object(gdrive_sync, "get_gdrive_service", return_value=fake_service),
                patch.object(gdrive_sync, "GDRIVE_FOLDER_ID", "ROOT_DRIVE_ID"),
                patch.object(gdrive_sync, "BASE_DIR", tmp),
                patch.object(gdrive_sync, "CODE_WATCH_FILES", ["main.py", "core/__init__.py", "core/bot.py"]),
                patch.object(gdrive_sync, "load_last_synced_file_hashes", return_value={}),
                patch.object(gdrive_sync, "save_last_synced_file_hashes"),
                patch.object(gdrive_sync, "write_daily_log"),
                patch.object(gdrive_sync, "upload_or_update_drive_file", side_effect=_fake_upload),
            ):
                ok, msg = gdrive_sync.sync_code_if_changed_sync(force=True)

        self.assertTrue(ok, msg)
        # 1. First created folder must be 'Linh Lung Bot' inside ROOT_DRIVE_ID
        self.assertEqual(len(fake_files.created), 2)
        root_folder = fake_files.created[0]
        core_folder = fake_files.created[1]
        self.assertEqual(root_folder["name"], "Linh Lung Bot")
        self.assertEqual(root_folder["parents"], ["ROOT_DRIVE_ID"])
        # 2. Second created folder must be 'core' inside 'Linh Lung Bot'
        self.assertEqual(core_folder["name"], "core")
        self.assertEqual(core_folder["parents"], [root_folder["id"]])
        # 3. main.py inside 'Linh Lung Bot', bot.py inside 'Linh Lung Bot/core/', __init__.py skipped
        self.assertEqual(uploaded_calls, [
            ("main.py", root_folder["id"]),
            ("bot.py", core_folder["id"]),
        ])


if __name__ == "__main__":
    unittest.main()
