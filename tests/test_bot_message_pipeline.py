"""Smoke test cho pipeline on_message sau khi tách core/bot_message_service.py (Giai đoạn 2)."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import asyncio
import contextlib
import time
import unittest

from core.bot_message_service import process_bot_message


class _FakeAuthor:
    def __init__(self, uid=1, name="Tester", bot=False):
        self.id = uid
        self.name = name
        self.display_name = name
        self.bot = bot


class _FakeChannel:
    def __init__(self, cid=10):
        self.id = cid
        self.parent_id = 0
        self.sent = []

    async def send(self, *args, **kwargs):
        self.sent.append((args, kwargs))


class _FakeMessage:
    def __init__(self, content="", cid=10, author=None):
        self.content = content
        self.channel = _FakeChannel(cid)
        self.author = author or _FakeAuthor()
        self.guild = None
        self.webhook_id = None
        self.mentions = []
        self.stickers = []
        self.attachments = []
        self.reactions = []

    async def add_reaction(self, emoji):
        self.reactions.append(emoji)


class _FakeBot:
    class user:
        id = 999


class FakeBotMod:
    """Mô phỏng module core.bot: mọi thuộc tính mà _load_env cần đều có."""

    ADMIN_CMD_CHANNEL_ID = 0
    AI_TEAM_CHANNEL_ID = 20
    ANNOUNCEMENT_CHANNEL_ID = 0
    BOT_LOG_CHANNEL_ID = 0
    GOSSIP_CHANNEL_ID = 0
    HALL_OF_FAME_CHANNEL_ID = 0
    LIBRARY_CHANNEL_ID = 0
    MAX_KNOWLEDGE_ITEMS = 500
    MEDIA_CONTRIB_CHANNEL_ID = 30
    REGISTER_CHANNEL_ID = 0
    RULES_CHANNEL_ID = 0
    SECT_CHANNEL_ID = 0
    WATCH_CHANNEL_ID = 10

    def __init__(self):
        self.calls = []
        self.tasks = []
        self._GUIDE_AUTHOR_COOLDOWN = {}
        self._MANAGED_BOT_IDS = set()
        self.state_lock = asyncio.Lock()
        self.asyncio = asyncio
        self.time = time
        self.random = __import__("random")

    # --- tiện ích ghi nhận lời gọi ---
    def _record(self, name, *args):
        self.calls.append((name, args))

    def _spawn_bot_task(self, coro):
        self.tasks.append(coro)
        with contextlib.suppress(Exception):
            coro.close()

    # --- các hàm sync ---
    def _is_register_channel(self, channel):
        return False

    def _is_admin_or_lookup_cmd_text(self, text):
        return False

    def _is_deep_game_question(self, text):
        return False

    def _is_history_lookup_needed(self, text):
        return False

    def _should_catch_random_chat(self, text, has_media=False):
        return False

    def _resolve_mentioned_characters(self, content, message):
        return ([], content)

    def resolve_called_characters(self, content):
        return []

    def analyze_visual_cues(self, content, gif_urls=None, has_image_att=None):
        return {"has_emoji": False, "has_visual": False, "emojis": [], "moods": []}

    def extract_gif_urls_from_message(self, message):
        return []

    def format_member_roles_str(self, roles):
        return "Thành viên"

    def get_member_roles(self, author):
        return []

    def get_member_profile_by_id(self, uid):
        return {"ingame_name": "", "sect": ""}

    def upsert_member_profile(self, *args):
        self._record("upsert_member_profile", *args)

    def append_memory(self, *args):
        self._record("append_memory", *args)

    def record_gossip_message(self, *args):
        self._record("record_gossip_message", *args)

    def should_attempt_learning(self, text):
        return False

    def describe_images_with_gemini_sync(self, images, content):
        return ""

    def learn_from_message_bg(self, *args):
        async def _noop():
            self._record("learn_from_message_bg")

        return _noop()

    def is_web_search_allowed(self, content, has_media=False):
        return False

    def has_specific_knowledge_match(self, text, stopwords):
        return False

    def has_exact_quest_match(self, text):
        self._record("has_exact_quest_match", text)
        return False

    def format_relevant_knowledge(self, query, stopwords, limit):
        return ""

    def search_ky_ngo_context(self, text):
        return "", False

    def search_nhan_gian_context(self, text):
        return "", False

    def search_historical_context(self, text, stopwords):
        return ""

    def get_recent_gossip_context(self, limit, max_age=None):
        return ""

    def list_knowledge(self, limit):
        return []

    def get_characters_config(self):
        return {"VN_STOPWORDS": set(), "RESPECTED_USER_IDS": set(), "characters": {"char_1": {"name": "Jessica"}, "char_2": {"name": "Mị Tỷ"}}}

    def has_admin_sync_permission(self, author):
        return False

    def _maybe_react_to_message(self, message, content):
        async def _noop():
            self._record("maybe_react")

        return _noop()

    # --- coroutine ---
    async def _handle_media_contribution(self, message):
        self._record("media_contribution")

    async def _handle_rules_or_announcement(self, message, channel_kind=""):
        self._record("rules_or_announcement", channel_kind)

    async def _handle_register_message(self, message, is_edit=False):
        self._record("register_message")

    async def _run_sync_baodanh(self, message):
        self._record("sync_baodanh")

    async def _handle_sect_message(self, message):
        self._record("sect_message")

    async def collect_image_attachments(self, message):
        return []

    async def fetch_sticker_and_gif_bytes(self, message, images, gif_urls):
        return []

    async def _extract_reply_context(self, message):
        return "", None, None

    async def handle_admin_commands(self, message, content, low_cmd):
        self._record("admin_commands", content)
        return False

    async def handle_lookup_commands(self, message, content, low_cmd, bot, ref_user):
        return False

    async def handle_economy_command(self, message, content, low_cmd):
        self._record("economy_command")
        return False

    async def extract_links_context(self, content):
        return ""

    async def process_hall_of_fame_activity(self, message, bot):
        self._record("hall_of_fame")

    async def auto_discover_knowledge_if_missing(self, *args, **kwargs):
        return ""

    def speak_as(self, *args, **kwargs):
        self.calls.append(("speak_as", args, kwargs))

        async def _noop():
            return None

        return _noop()

    async def send_webhook(self, *args, **kwargs):
        return True


def _run(coro):
    return asyncio.run(coro)


class TestBotMessagePipeline(unittest.TestCase):
    def test_bo_qua_tin_nhan_cua_bot(self):
        mod = FakeBotMod()
        msg = _FakeMessage("hello", cid=10, author=_FakeAuthor(bot=True))
        _run(process_bot_message(mod, _FakeBot(), msg, char_key="char_1", is_primary=True, handle_commands=True))
        self.assertEqual(mod.calls, [])

    def test_kenh_media_duoc_dinh_tuyen(self):
        mod = FakeBotMod()
        msg = _FakeMessage("ảnh nè", cid=30)
        _run(process_bot_message(mod, _FakeBot(), msg, char_key="char_1", is_primary=True, handle_commands=True))
        self.assertIn("media_contribution", [c[0] for c in mod.calls])

    def test_chat_chung_chi_hong_chuyen_khong_tra_loi(self):
        mod = FakeBotMod()
        msg = _FakeMessage("hôm nay trời đẹp ghê", cid=10)
        _run(process_bot_message(mod, _FakeBot(), msg, char_key="char_1", is_primary=True, handle_commands=True))
        names = [c[0] for c in mod.calls]
        self.assertIn("record_gossip_message", names)
        self.assertNotIn("speak_as", names)

    def test_goi_ten_thi_tra_loi_dung_nhan_vat(self):
        mod = FakeBotMod()
        mod._resolve_mentioned_characters = lambda content, message: (["char_2"], "Jessica ơi")
        mod._spawn_bot_task = lambda coro: coro.close()
        msg = _FakeMessage("Jessica ơi", cid=20)
        _run(process_bot_message(mod, _FakeBot(), msg, char_key="char_1", is_primary=True, handle_commands=True))
        speak_calls = [c for c in mod.calls if c[0] == "speak_as"]
        self.assertEqual(len(speak_calls), 1)
        self.assertEqual(speak_calls[0][1][0], "char_2")


if __name__ == "__main__":
    unittest.main()
