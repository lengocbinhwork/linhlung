from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import asyncio
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import core.config as config
import services.channel_handlers as channel_handlers
import services.schedulers as schedulers


class TestChannelMapAndHandlers(unittest.TestCase):
    def test_authoritative_13_channel_ids(self):
        self.assertEqual(config.BOT_LOG_CHANNEL_ID, 1576386745514197152)
        self.assertEqual(config.ADMIN_CMD_CHANNEL_ID, 1576471010553626624)
        self.assertEqual(config.WELCOME_CHANNEL_ID, 1576369255773904937)
        self.assertEqual(config.SECT_CHANNEL_ID, 1576369357594951730)
        self.assertEqual(config.REGISTER_CHANNEL_ID, 1576458271898730566)
        self.assertEqual(config.RULES_CHANNEL_ID, 1576372825072210000)
        self.assertEqual(config.ANNOUNCEMENT_CHANNEL_ID, 1576376217110585524)
        self.assertEqual(config.LIBRARY_CHANNEL_ID, 1576467921037824150)
        self.assertEqual(config.MEDIA_CONTRIB_CHANNEL_ID, 1581511928252211220)
        self.assertEqual(config.GOSSIP_CHANNEL_ID, 1578032822860521523)
        self.assertEqual(config.WATCH_CHANNEL_ID, 1576380046506205194)
        self.assertEqual(config.HOLIDAY_CHANNEL_ID, 1576380046506205194)
        self.assertEqual(config.HALL_OF_FAME_CHANNEL_ID, 1576380378313134340)
        self.assertEqual(config.AI_TEAM_CHANNEL_ID, 1586623298182320339)

    def test_register_channel_detection(self):
        self.assertTrue(
            channel_handlers._is_register_channel(SimpleNamespace(id=1576458271898730566, name="nhập-môn-báo-danh"))
        )
        self.assertFalse(
            channel_handlers._is_register_channel(SimpleNamespace(id=1576369357594951730, name="lưu-phái-đường"))
        )

    def test_ingame_parser_filters_v4_prefix_commands(self):
        self.assertEqual(channel_handlers._parse_ingame_registration(".", "TieuMan"), "TieuMan")
        self.assertEqual(channel_handlers._parse_ingame_registration("Tên ingame: Hạo Thiên", "X"), "Hạo Thiên")
        self.assertEqual(channel_handlers._parse_ingame_registration("IGN - LinhNhi", "X"), "LinhNhi")
        for cmd in ("/help", "!ping", "shealth", "ssyncbaodanh", "ssynccode", "ssynclog", "schannels", "svaitro"):
            self.assertEqual(channel_handlers._parse_ingame_registration(cmd, "X"), "", msg=f"Should filter {cmd}")

    def test_welcome_message_content_and_no_role_ping(self):
        mock_send = AsyncMock(return_value=True)
        with patch("services.discord_sender.send_webhook", mock_send):
            ok = asyncio.run(channel_handlers._handle_welcome_member(SimpleNamespace(id=123456)))
        self.assertTrue(ok)
        args, kwargs = mock_send.call_args
        self.assertEqual(args[0], "char_1")
        self.assertIn("Nghênh Khách Đường", args[1])
        self.assertIn("<#1576372825072210000>", args[1])
        self.assertIn("<#1576458271898730566>", args[1])
        self.assertIn("<#1576369357594951730>", args[1])
        self.assertIn("<#1576380046506205194>", args[1])
        self.assertEqual(kwargs.get("mention_user_ids"), [123456])
        self.assertIsNone(kwargs.get("mention_role_ids"))
        self.assertEqual(kwargs.get("target_channel_id"), 1576369255773904937)

    def test_events_data_tet_2027_and_holiday_channel(self):
        raw = (ROOT / "data" / "events_data.json").read_text(encoding="utf-8")
        self.assertNotIn("Bính Ngọ", raw)
        self.assertIn("Đinh Mùi", raw)
        self.assertIn("vạn sự cát tường", raw)
        data = json.loads(raw)
        self.assertEqual(data.get("holiday_channel_id"), 1576380046506205194)
        self.assertEqual(data.get("holiday_max_late_minutes"), 1440)

    def test_autochat_routes_to_ai_team_channel(self):
        src = (ROOT / "services/schedulers.py").read_text(encoding="utf-8")
        self.assertEqual(src.count("target_channel_id=AI_TEAM_CHANNEL_ID or WATCH_CHANNEL_ID"), 4)
        self.assertNotIn("target_channel_id=ANNOUNCEMENT_CHANNEL_ID or WATCH_CHANNEL_ID", src)
        self.assertEqual(schedulers.AI_TEAM_CHANNEL_ID, 1586623298182320339)



    def test_legacy_watch_channel_guard_source(self):
        cfg_src = (ROOT / "shared/config.py").read_text(encoding="utf-8")
        self.assertIn("1579488564004130977", cfg_src)
        self.assertIn("WATCH_CHANNEL_ID = 1576380046506205194", cfg_src)


if __name__ == "__main__":
    unittest.main()
