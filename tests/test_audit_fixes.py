from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import asyncio
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import services.schedulers as schedulers
import services.discord_sender as discord_sender
import core.memory_engine as memory_engine


class TestAuditFixes(unittest.TestCase):
    def test_reminder_due_now_grace_window(self):
        ev = {"at": "05:00", "days": ["sun"]}
        # Sun 2026-12-20
        self.assertFalse(schedulers._is_reminder_due_now(ev, datetime(2026, 12, 20, 4, 59), grace_minutes=5))
        self.assertTrue(schedulers._is_reminder_due_now(ev, datetime(2026, 12, 20, 5, 0), grace_minutes=5))
        self.assertTrue(schedulers._is_reminder_due_now(ev, datetime(2026, 12, 20, 5, 3), grace_minutes=5))
        self.assertTrue(schedulers._is_reminder_due_now(ev, datetime(2026, 12, 20, 5, 5), grace_minutes=5))
        self.assertFalse(schedulers._is_reminder_due_now(ev, datetime(2026, 12, 20, 5, 6), grace_minutes=5))
        # Wrong weekday
        self.assertFalse(schedulers._is_reminder_due_now(ev, datetime(2026, 12, 21, 5, 0), grace_minutes=5))
        # Invalid time format
        self.assertFalse(schedulers._is_reminder_due_now({"at": "bad"}, datetime(2026, 12, 20, 5, 0), grace_minutes=5))

    def test_save_json_set_sync_atomic(self):
        with tempfile.TemporaryDirectory() as td:
            fp = str(Path(td) / "state.json")
            schedulers._save_json_set_sync(fp, {"b_item", "a_item"})
            self.assertFalse(Path(fp + ".tmp").exists())
            self.assertEqual(json.loads(Path(fp).read_text(encoding="utf-8")), ["a_item", "b_item"])

    def test_guild_reminder_routes_to_ai_team_channel(self):
        src = (ROOT / "services/schedulers.py").read_text(encoding="utf-8")
        self.assertIn("async def guild_reminder_loop", src)
        self.assertIn("target_channel_id=AI_TEAM_CHANNEL_ID or WATCH_CHANNEL_ID", src)
        self.assertEqual(src.count("target_channel_id=AI_TEAM_CHANNEL_ID or WATCH_CHANNEL_ID"), 4)

    def test_export_knowledge_snapshot_atomic(self):
        with tempfile.TemporaryDirectory() as td:
            fp = str(Path(td) / "snap.json")
            with patch.object(memory_engine, "list_knowledge", return_value=[{"subject": "s", "fact": "f"}]):
                out = memory_engine.export_knowledge_snapshot(fp)
            self.assertEqual(out, fp)
            self.assertFalse(Path(fp + ".tmp").exists())
            self.assertEqual(json.loads(Path(fp).read_text(encoding="utf-8")), [{"subject": "s", "fact": "f"}])

    def test_send_webhook_logs_missing_webhook_fallback(self):
        fake_cfg = {"characters": {"char_1": {"name": "Jessica", "webhook": ""}}}
        with patch.object(discord_sender, "get_characters_config", return_value=fake_cfg), \
             patch.object(discord_sender, "get_bot_client", return_value=None), \
             self.assertLogs("linhlung.discord_sender", level="INFO") as cm:
            ok = asyncio.run(discord_sender.send_webhook("char_1", "test msg", target_channel_id=1586623298182320339))
        self.assertFalse(ok)
        printed = " ".join(cm.output)
        self.assertIn("1586623298182320339", printed)
        self.assertIn("chưa cấu hình webhook", printed)

    def test_send_bot_log_throttled_cooldown(self):
        discord_sender._BOT_LOG_COOLDOWN.clear()
        mock_log = AsyncMock(return_value=True)
        with patch.object(discord_sender, "send_bot_log", mock_log):
            r1 = asyncio.run(discord_sender.send_bot_log_throttled("k_test", "msg1", cooldown_sec=60.0))
            r2 = asyncio.run(discord_sender.send_bot_log_throttled("k_test", "msg2", cooldown_sec=60.0))
        self.assertTrue(r1)
        self.assertFalse(r2)
        self.assertEqual(mock_log.call_count, 1)

    def test_send_webhook_triggers_throttled_log_on_missing_webhook(self):
        fake_cfg = {"characters": {"char_1": {"name": "Jessica", "webhook": ""}}}
        mock_tlog = AsyncMock(return_value=True)
        with patch.object(discord_sender, "get_characters_config", return_value=fake_cfg), \
             patch.object(discord_sender, "get_bot_client", return_value=None), \
             patch.object(discord_sender, "send_bot_log_throttled", mock_tlog):
            ok = asyncio.run(discord_sender.send_webhook("char_1", "test msg", target_channel_id=1586623298182320339))
        self.assertFalse(ok)
        self.assertEqual(mock_tlog.call_count, 1)

    def test_hof_activity_routed_to_command_bot_only_when_enabled(self):
        bot_src = (ROOT / "core/bot.py").read_text(encoding="utf-8") + "\n" + (ROOT / "core/bot_message_service.py").read_text(encoding="utf-8")
        # Jessica (create_bot) must guard process_hall_of_fame_activity behind handle_commands
        self.assertIn("if handle_commands and is_main_chat:", bot_src)
        # Command bot (Linh Lung) runs process_hall_of_fame_activity unconditionally on is_main_chat
        cmd_part = bot_src.split("def create_command_bot", 1)[1]
        self.assertIn("if is_main_chat:", cmd_part)
        self.assertIn("process_hall_of_fame_activity(message, bot)", cmd_part)

    def test_detect_image_mime_magic_bytes(self):
        import services.media_extractor as media_extractor
        self.assertEqual(media_extractor._detect_image_mime(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16, "fake.jpg"), "image/png")
        self.assertEqual(media_extractor._detect_image_mime(b"\xff\xd8\xff\xe0" + b"\x00" * 16, "fake.png"), "image/jpeg")
        self.assertEqual(media_extractor._detect_image_mime(b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 8, "x"), "image/webp")
        self.assertEqual(media_extractor._detect_image_mime(b"GIF89a" + b"\x00" * 16, "x"), "image/gif")
        self.assertEqual(media_extractor._detect_image_mime(b"bad", "a.png"), "")

    def test_media_img_stops_immediately_on_400_invalid_argument(self):
        import services.media_extractor as media_extractor
        bad_client = MagicMock()
        bad_client.models.generate_content.side_effect = Exception("400 INVALID_ARGUMENT. Unable to process input image.")
        fake_imgs = [{"filename": "bad.png", "mime_type": "image/png", "bytes": b"\x89PNG\r\n\x1a\n" + b"\x00" * 16}]
        fake_types = MagicMock()
        fake_types.Part.from_bytes.return_value = "part"
        fake_types.GenerateContentConfig.return_value = "cfg"
        with patch.object(media_extractor, "FALLBACK_MODELS", ["m1", "m2"]), \
             patch.object(media_extractor, "get_cached_gemini_clients", return_value=[(1, 2, bad_client), (2, 2, bad_client)]), \
             patch.object(media_extractor, "types", fake_types):
            res = media_extractor.describe_images_with_gemini_sync(fake_imgs)
        self.assertEqual(res, "")
        self.assertEqual(bad_client.models.generate_content.call_count, 1)


    def test_bot_on_member_update_uses_get_member_roles(self):
        from pathlib import Path
        src = Path("core/bot.py").read_text(encoding="utf-8")
        self.assertNotIn("format_member_roles_str(after)", src)
        self.assertIn("format_member_roles_str(get_member_roles(after))", src)

if __name__ == "__main__":
    unittest.main()
