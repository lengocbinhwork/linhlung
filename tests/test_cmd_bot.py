from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import asyncio
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Inject lightweight discord stub if discord.py is not installed in sandbox
if "discord" not in sys.modules:
    _d = types.ModuleType("discord")
    _ui = types.ModuleType("discord.ui")
    _app = types.ModuleType("discord.app_commands")
    class _StubView:
        def __init__(self, timeout=None):
            self.timeout = timeout
        def add_item(self, item):
            pass
    class _StubButton:
        def __init__(self, *args, **kwargs):
            pass
    class _StubSelect:
        def __init__(self, *args, **kwargs):
            pass
    _ui.View = _StubView
    _ui.Button = _StubButton
    _ui.Select = _StubSelect
    _ui.button = lambda *a, **k: (lambda fn: fn)
    _ui.select = lambda *a, **k: (lambda fn: fn)
    _d.ui = _ui
    _d.app_commands = _app
    _d.ButtonStyle = SimpleNamespace(primary=1, secondary=2, success=3, danger=4)
    _d.Interaction = object
    _d.Message = object
    _d.Embed = lambda **kw: SimpleNamespace(**kw)
    _d.Color = SimpleNamespace(gold=lambda: 0, blue=lambda: 0, green=lambda: 0, red=lambda: 0, purple=lambda: 0)
    sys.modules["discord"] = _d
    sys.modules["discord.ui"] = _ui
    sys.modules["discord.app_commands"] = _app


import core.bot as bot_mod
import main as main_mod
import core.config as config


class _FakeIntents:
    @classmethod
    def default(cls):
        return cls()


class _FakeClient:
    def __init__(self, intents=None):
        self.intents = intents
        self.events = {}
        self.user = SimpleNamespace(id=111111, name="FakeBot")
        self.added_views = []

    def event(self, fn):
        self.events[fn.__name__] = fn
        return fn

    def add_view(self, view):
        self.added_views.append(view)

    async def start(self, token):
        return token

    def run(self, token):
        return token


class _FakeCommandTree:
    def __init__(self, client):
        self.client = client
        self.synced = False

    async def sync(self):
        self.synced = True
        return []


class _FakeDiscord:
    Intents = _FakeIntents
    Client = _FakeClient


class _FakeAppCommands:
    CommandTree = _FakeCommandTree


class TestCommandBotRouting(unittest.TestCase):
    def test_command_classifiers(self):
        for cmd in ("sdiemdanh", "svi", "sxu", "sbalance", "scauca", "sdaomo", "sbank", "sdeposit", "sban all", "skinhte", "Svi", "scap", "slevel"):
            self.assertTrue(bot_mod._is_economy_cmd_text(cmd), f"Expected economy cmd: {cmd}")
        self.assertFalse(bot_mod._is_economy_cmd_text("xin chào mọi người"))

        for cmd in ("shealth", "susage", "ssetuptable", "ssynclog", "sghim 123", "ssetrate 0.5", "sforget abc", "svaitro", "shoso Tieu", "skienthuc", "ssyncbaodanh"):
            self.assertTrue(bot_mod._is_admin_or_lookup_cmd_text(cmd), f"Expected admin/lookup cmd: {cmd}")
        self.assertFalse(bot_mod._is_admin_or_lookup_cmd_text("hôm nay đi đâu chơi?"))

    def test_linhlung_handles_commands_only(self):
        mock_econ = AsyncMock(return_value=True)
        mock_admin = AsyncMock(return_value=False)
        mock_lookup = AsyncMock(return_value=True)
        mock_register_slash = MagicMock()

        with (
            patch.object(bot_mod, "discord", _FakeDiscord),
            patch.object(bot_mod, "app_commands", _FakeAppCommands),
            patch.object(bot_mod, "register_slash_commands", mock_register_slash),
            patch.object(bot_mod, "handle_economy_command", mock_econ),
            patch.object(bot_mod, "handle_admin_commands", mock_admin),
            patch.object(bot_mod, "handle_lookup_commands", mock_lookup),
        ):
            cmd_bot = bot_mod.create_command_bot(char_key="cmd_bot")
            self.assertEqual(mock_register_slash.call_count, 1)

            # Economy command in gossip channel
            msg_econ = SimpleNamespace(
                author=SimpleNamespace(id=999, bot=False, display_name="User", name="User"),
                channel=SimpleNamespace(id=config.GOSSIP_CHANNEL_ID, parent_id=0),
                content="sdiemdanh",
                webhook_id=None,
                reference=None,
            )
            asyncio.run(cmd_bot.events["on_message"](msg_econ))
            mock_econ.assert_awaited_once()

            # Lookup command in main chat channel
            msg_lookup = SimpleNamespace(
                author=SimpleNamespace(id=999, bot=False, display_name="User", name="User"),
                channel=SimpleNamespace(id=config.WATCH_CHANNEL_ID, parent_id=0),
                content="shoso",
                webhook_id=None,
                reference=None,
            )
            asyncio.run(cmd_bot.events["on_message"](msg_lookup))
            mock_lookup.assert_awaited_once()

    def test_jessica_skips_commands_when_handle_commands_false(self):
        mock_econ = AsyncMock(return_value=True)
        mock_admin = AsyncMock(return_value=True)
        mock_lookup = AsyncMock(return_value=True)
        mock_gossip = AsyncMock()
        mock_register_slash = MagicMock()

        with (
            patch.object(bot_mod, "discord", _FakeDiscord),
            patch.object(bot_mod, "app_commands", _FakeAppCommands),
            patch.object(bot_mod, "register_slash_commands", mock_register_slash),
            patch.object(bot_mod, "handle_economy_command", mock_econ),
            patch.object(bot_mod, "handle_admin_commands", mock_admin),
            patch.object(bot_mod, "handle_lookup_commands", mock_lookup),
            patch.object(bot_mod, "_handle_gossip_message", mock_gossip),
        ):
            j_bot = bot_mod.create_bot(char_key="char_1", is_primary=True, handle_commands=False)
            mock_register_slash.assert_not_called()

            # Economy cmd in gossip channel is skipped by Jessica
            msg_econ = SimpleNamespace(
                author=SimpleNamespace(id=999, bot=False, display_name="User", name="User"),
                channel=SimpleNamespace(id=config.GOSSIP_CHANNEL_ID, parent_id=0),
                content="sdiemdanh",
                webhook_id=None,
                reference=None,
            )
            asyncio.run(j_bot.events["on_message"](msg_econ))
            mock_econ.assert_not_awaited()
            mock_gossip.assert_not_awaited()

            # Admin cmd in admin channel is skipped by Jessica
            msg_admin = SimpleNamespace(
                author=SimpleNamespace(id=999, bot=False, display_name="User", name="User"),
                channel=SimpleNamespace(id=config.ADMIN_CMD_CHANNEL_ID, parent_id=0),
                content="shealth",
                webhook_id=None,
                reference=None,
                attachments=[],
                stickers=[],
                embeds=[],
            )
            asyncio.run(j_bot.events["on_message"](msg_admin))
            mock_admin.assert_not_awaited()
            mock_lookup.assert_not_awaited()

    def test_main_multi_bot_wires_all_three(self):
        created = []

        def fake_create_bot(char_key="char_1", is_primary=True, handle_commands=True):
            c = _FakeClient()
            created.append(("ai", char_key, is_primary, handle_commands))
            return c

        def fake_create_cmd_bot(char_key="cmd_bot"):
            c = _FakeClient()
            created.append(("cmd", char_key, True, True))
            return c

        with (
            patch.object(main_mod, "create_bot", fake_create_bot),
            patch.object(main_mod, "create_command_bot", fake_create_cmd_bot),
        ):
            asyncio.run(main_mod._run_multi_bots("tok_j", "tok_a", "tok_l"))

        self.assertEqual(
            created,
            [
                ("ai", "char_1", True, False),
                ("ai", "char_2", False, False),
                ("cmd", "cmd_bot", True, True),
            ],
        )


    def test_linhlung_handles_ssyncbaodanh_in_admin_channel(self):
        mock_admin = AsyncMock(return_value=False)
        mock_lookup = AsyncMock(return_value=True)
        with (
            patch.object(bot_mod, "discord", _FakeDiscord),
            patch.object(bot_mod, "app_commands", _FakeAppCommands),
            patch.object(bot_mod, "register_slash_commands", MagicMock()),
            patch.object(bot_mod, "handle_admin_commands", mock_admin),
            patch.object(bot_mod, "handle_lookup_commands", mock_lookup),
        ):
            cmd_bot = bot_mod.create_command_bot(char_key="cmd_bot")
            msg = SimpleNamespace(
                author=SimpleNamespace(id=999, bot=False, display_name="Admin", name="Admin"),
                channel=SimpleNamespace(id=config.ADMIN_CMD_CHANNEL_ID, parent_id=0),
                content="ssyncbaodanh",
                webhook_id=None,
                reference=None,
            )
            asyncio.run(cmd_bot.events["on_message"](msg))
            mock_lookup.assert_awaited_once()

    def test_jessica_ignores_other_bot_messages(self):
        mock_media = AsyncMock(return_value=[])
        with (
            patch.object(bot_mod, "discord", _FakeDiscord),
            patch.object(bot_mod, "app_commands", _FakeAppCommands),
            patch.object(bot_mod, "register_slash_commands", MagicMock()),
            patch.object(bot_mod, "collect_image_attachments", mock_media),
        ):
            j_bot = bot_mod.create_bot(char_key="char_1", is_primary=True, handle_commands=False)
            msg = SimpleNamespace(
                author=SimpleNamespace(id=555555, bot=True, display_name="LinhLung", name="LinhLung"),
                channel=SimpleNamespace(id=config.WATCH_CHANNEL_ID, parent_id=0),
                content="Hệ thống đã sẵn sàng",
                webhook_id=None,
                reference=None,
            )
            asyncio.run(j_bot.events["on_message"](msg))
            mock_media.assert_not_awaited()

if __name__ == "__main__":
    unittest.main(verbosity=2)
