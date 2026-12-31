from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import bot as bot_mod
from core import config
from core import logger_setup
from services import gdrive_sync


class TestV61V8AuditFixes(unittest.TestCase):
    def test_v8_01_02_03_paths_resolve_to_project_root(self):
        repo_root = Path(__file__).resolve().parent.parent
        self.assertEqual(Path(config.BASE_DIR).resolve(), repo_root)
        # config.py must load .env from repo root, not core/.env
        cfg_src = (repo_root / "shared" / "config.py").read_text(encoding="utf-8")
        self.assertIn(
            'os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")',
            cfg_src,
        )
        # bot.py must resolve data/ from repo root, not core/data
        bot_src = Path(bot_mod.__file__).read_text(encoding="utf-8")
        self.assertIn(
            'os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")',
            bot_src,
        )
        # logger_setup.py must resolve chat_logs/ from repo root, not core/chat_logs
        log_src = (repo_root / "shared" / "logger_setup.py").read_text(encoding="utf-8")
        self.assertIn(
            'os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "chat_logs")',
            log_src,
        )

    def test_v8_04_gdrive_save_hashes_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = os.path.join(tmp, ".code_sync_state.json")
            with patch.object(gdrive_sync, "CODE_SYNC_STATE_FILE", state_path):
                gdrive_sync.save_last_synced_file_hashes({"main.py": "abc123"})
            self.assertTrue(os.path.isfile(state_path))
            self.assertFalse(os.path.exists(f"{state_path}.tmp"))
            data = json.loads(Path(state_path).read_text(encoding="utf-8"))
            self.assertEqual(data["files"]["main.py"], "abc123")

    def test_v8_06_readme_documents_package_folders(self):
        readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
        for folder in ("core/", "economy/", "community/", "services/"):
            self.assertIn(folder, readme)


if __name__ == "__main__":
    unittest.main()
