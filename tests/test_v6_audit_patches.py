"""Unit tests for V6 audit patches (HIGH/MEDIUM fixes)."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import os
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import services.db_core as db_core
import services.media_extractor as media_extractor
import core.ai_engine as ai_engine


class TestV6AuditPatches(unittest.TestCase):
    def test_v6_01_ai_engine_stops_retry_on_400_invalid_argument(self):
        fake_client_1 = MagicMock()
        fake_client_2 = MagicMock()
        call_count = {"n": 0}

        def fake_generate(*args, **kwargs):
            call_count["n"] += 1
            raise RuntimeError("400 INVALID_ARGUMENT: Unable to process input image")

        fake_client_1.models.generate_content.side_effect = fake_generate
        fake_client_2.models.generate_content.side_effect = fake_generate

        fake_types = MagicMock()
        fake_types.GenerateContentConfig.return_value = "cfg"
        with (
            patch.object(ai_engine, "types", fake_types),
            patch.object(ai_engine, "get_cached_gemini_clients", return_value=[(1, 2, fake_client_1), (2, 2, fake_client_2)]),
            patch.object(ai_engine, "FALLBACK_MODELS", ["m1", "m2"]),
            patch.object(ai_engine, "record_api_usage"),
            patch.object(ai_engine, "build_thinking_context", return_value=""),
            patch.object(ai_engine, "format_history", return_value=""),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                ai_engine.generate_reply_sync("char_1", "hello")
            self.assertIn("400 INVALID_ARGUMENT", str(ctx.exception))
            self.assertEqual(call_count["n"], 1, "Must stop immediately on first 400 INVALID_ARGUMENT")

    def test_v6_02_db_column_exists_enforces_allowlist(self):
        conn = sqlite3.connect(":memory:")
        try:
            with self.assertRaises(ValueError):
                db_core._column_exists(conn, "sqlite_master", "name")
            with self.assertRaises(ValueError):
                db_core._column_exists(conn, "unknown_table; DROP TABLE x", "id")
        finally:
            conn.close()

    def test_v6_02_wal_checkpoint_and_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            test_db = os.path.join(tmp, "test.db")
            with patch.object(db_core, "DB_PATH", test_db):
                db_core.init_db()
                res = db_core.run_wal_checkpoint("PASSIVE")
                self.assertEqual(len(res), 3)
                with self.assertRaises(ValueError):
                    db_core.run_wal_checkpoint("INVALID_MODE")
                conn = sqlite3.connect(test_db)
                try:
                    idx_names = [
                        r[0]
                        for r in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='game_rounds'"
                        ).fetchall()
                    ]
                    self.assertIn("idx_game_rounds_created_at", idx_names)
                finally:
                    conn.close()

    def test_v6_03_media_extractor_magic_bytes_priority(self):
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        gif_bytes = b"GIF89a" + b"\x00" * 16
        webp_bytes = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 8
        html_bytes = b"<!DOCTYPE html><html><body>not an image</body></html>"

        self.assertEqual(media_extractor._detect_image_mime(png_bytes, "fake.gif", "image/gif"), "image/png")
        self.assertEqual(media_extractor._detect_image_mime(gif_bytes, "fake.png", "image/png"), "image/gif")
        self.assertEqual(media_extractor._detect_image_mime(webp_bytes, "fake.jpg", "text/html"), "image/webp")
        self.assertEqual(media_extractor._detect_image_mime(html_bytes, "", "text/html"), "")


if __name__ == "__main__":
    unittest.main()
