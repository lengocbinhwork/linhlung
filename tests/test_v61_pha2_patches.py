"""Hồi quy cho các bản vá V6.1 Pha 2 (SEC-01, WIR-01, SEC-02, SEC-03, PKG-01, CI-01, DOC-01/02, BAK-01)."""
from __future__ import annotations

from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import asyncio
import importlib.util
import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import core.bot as bot_mod
import core.commands_slash_service as slash_mod
import shared.config as config
import shared.logger_setup as logger_setup
import services.db_core as db_core
import services.web_research as web_research

ROOT = Path(__file__).resolve().parents[1]


def _src(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


class TestDockerIgnoreSecrets(unittest.TestCase):
    def test_dockerignore_loai_bi_mat_va_state_runtime(self):
        lines = {ln.strip() for ln in _src(".dockerignore").splitlines() if ln.strip() and not ln.strip().startswith("#")}
        for pattern in (
            ".env",
            "token.json",
            "gdrive_credentials_3.json",
            ".code_sync_state.json",
            ".data_sync_state.json",
            "reminder_sent.json",
            "data/*_state.json",
            "*.pem",
            "*.key",
        ):
            self.assertIn(pattern, lines, f".dockerignore thiếu {pattern}")

    def test_gitignore_cung_chan_pem_key(self):
        gi = _src(".gitignore")
        self.assertIn("*.pem", gi)
        self.assertIn("*.key", gi)


class _FlakyClient:
    instances: list["_FlakyClient"] = []

    def __init__(self, intents=None):
        self.intents = intents
        self.events = {}
        self.user = SimpleNamespace(id=111111, name="FakeBot")
        self.add_view_calls = 0
        self.fail_add_view = True
        _FlakyClient.instances.append(self)

    def event(self, fn):
        self.events[fn.__name__] = fn
        return fn

    def add_view(self, view):
        self.add_view_calls += 1
        if self.fail_add_view:
            raise ValueError("add_view lỗi tạm thời")

    async def start(self, token):
        return token

    def run(self, token):
        return token


class _FlakyTree:
    instances: list["_FlakyTree"] = []

    def __init__(self, client):
        self.client = client
        self.sync_calls = 0
        self.fail_sync = True
        _FlakyTree.instances.append(self)

    async def sync(self):
        self.sync_calls += 1
        if self.fail_sync:
            raise OSError("tree.sync lỗi tạm thời")
        return ["cmd_1", "cmd_2"]


class TestStartupFlagsRetryAfterFailure(unittest.TestCase):
    def test_wir01_bat_co_sau_khi_thanh_cong_va_reconnect_thu_lai(self):
        _FlakyClient.instances.clear()
        _FlakyTree.instances.clear()

        class _FakeDiscord:
            Intents = SimpleNamespace(default=lambda: SimpleNamespace())
            Client = _FlakyClient

        fake_app = SimpleNamespace(CommandTree=_FlakyTree)
        with (
            patch.object(bot_mod, "discord", _FakeDiscord),
            patch.object(bot_mod, "app_commands", fake_app),
            patch.object(bot_mod, "register_slash_commands"),
            patch.object(bot_mod, "register_bot_client"),
            patch.object(bot_mod, "init_db"),
            patch.object(bot_mod, "_register_persistent_ui"),
            patch.object(bot_mod, "SectButtonPanelView", lambda: object()),
        ):
            bot = bot_mod.create_command_bot("cmd_bot")
            bot.cmd_boot_logged = True
            tree = _FlakyTree.instances[-1]
            on_ready = bot.events["on_ready"]

            asyncio.run(on_ready())
            self.assertEqual(bot.add_view_calls, 1)
            self.assertEqual(tree.sync_calls, 1)
            self.assertFalse(getattr(bot, "sect_view_registered", False))
            self.assertFalse(getattr(bot, "slash_synced", False))

            bot.fail_add_view = False
            tree.fail_sync = False
            asyncio.run(on_ready())
            self.assertEqual(bot.add_view_calls, 2)
            self.assertEqual(tree.sync_calls, 2)
            self.assertTrue(bot.sect_view_registered)
            self.assertTrue(bot.slash_synced)
            self.assertEqual(bot.slash_synced_count, 2)

            asyncio.run(on_ready())
            self.assertEqual(bot.add_view_calls, 2)
            self.assertEqual(tree.sync_calls, 2)

    def test_wir01_bot_chinh_cung_gan_co_sau_loi_goi(self):
        src = _src("core/bot.py")
        self.assertEqual(
            src.count("bot.add_view(SectButtonPanelView())\n                bot.sect_view_registered = True"),
            2,
        )
        self.assertEqual(
            src.count("synced_cmds = await tree.sync()\n                bot.slash_synced = True"),
            2,
        )
        self.assertNotIn("bot.sect_view_registered = True\n            try:", src)
        self.assertNotIn("bot.slash_synced = True\n            try:", src)


class _FakeInteraction:
    def __init__(self):
        self.response = SimpleNamespace(defer=AsyncMock())
        self.followup = SimpleNamespace(send=AsyncMock())
        self.user = SimpleNamespace(display_name="Tester", name="Tester")


class TestSlashHoiAiErrorMasking(unittest.TestCase):
    def test_sec02_khong_lo_exception_ra_nguoi_dung(self):
        commands = {}
        fake_tree = SimpleNamespace(command=lambda **kw: (lambda fn: commands.setdefault(kw["name"], fn)))
        fake_app = SimpleNamespace(
            describe=lambda **kw: (lambda fn: fn),
            choices=lambda **kw: (lambda fn: fn),
            Choice=lambda **kw: SimpleNamespace(**kw),
        )
        cmd_mod = SimpleNamespace(
            discord=SimpleNamespace(Embed=lambda **kw: SimpleNamespace(**kw)),
            app_commands=fake_app,
            KnowledgePaginationView=object,
            MAX_KNOWLEDGE_ITEMS=200,
            _paginate_lines=lambda lines: [lines],
            asyncio=asyncio,
            format_relevant_knowledge=lambda *a: "",
            generate_reply_sync=MagicMock(side_effect=RuntimeError("secret-api-key-leak")),
            get_characters_config=lambda: {
                "characters": {"char_1": {"name": "Jessica"}, "char_2": {"name": "Mị Tỷ"}},
                "VN_STOPWORDS": set(),
            },
            get_events_data=lambda: {},
            list_knowledge=lambda *a: [],
            random=SimpleNamespace(choice=lambda seq: seq[0]),
            re=re,
            search_historical_context=lambda *a: "",
        )
        slash_mod._register_info_and_ai(cmd_mod, fake_tree)
        self.assertIn("hoi_ai", commands)

        interaction = _FakeInteraction()
        fake_log = MagicMock()
        with patch.object(slash_mod, "_log", fake_log):
            asyncio.run(commands["hoi_ai"](interaction, "hỏi thử", "char_1"))

        sent = interaction.followup.send.await_args.args[0]
        self.assertIn("Hiện chưa thể phản hồi ngay", sent)
        self.assertNotIn("secret-api-key-leak", sent)
        self.assertNotIn("RuntimeError", sent)
        fake_log.warning.assert_called_once()
        self.assertTrue(fake_log.warning.call_args.kwargs.get("exc_info"))


class _FakeContent:
    def __init__(self, data: bytes):
        self._data = data
        self.read_sizes: list[int] = []

    async def read(self, n: int = -1):
        self.read_sizes.append(n)
        return self._data[:n]


class _FakeResp:
    def __init__(self, payload):
        self.status = 200
        self.headers = {}
        self.content = _FakeContent(json.dumps(payload).encode("utf-8"))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self, content_type=None):
        raise AssertionError("SEC-03: không được gọi resp.json() không giới hạn byte")


class _FakeSession:
    calls: list[tuple[str, dict]] = []
    responses: list[_FakeResp] = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def get(self, url, **kwargs):
        _FakeSession.calls.append((url, kwargs))
        return _FakeSession.responses.pop(0)


class TestWikiFetchByteLimit(unittest.TestCase):
    def test_sec03_wiki_doc_gioi_han_byte_va_khong_follow_redirect(self):
        _FakeSession.calls = []
        payload = {"query": {"search": [{"title": "Nghịch Thủy Hàn", "snippet": "nội dung tóm tắt đủ dài để lấy"}]}}
        _FakeSession.responses = [_FakeResp(payload), _FakeResp(payload)]
        fake_aiohttp = SimpleNamespace(ClientSession=_FakeSession, ClientTimeout=lambda **kw: None)

        async def _main():
            with patch.object(web_research, "aiohttp", fake_aiohttp):
                return await web_research._public_web_search_async("Nghịch Thủy Hàn")

        out = asyncio.run(_main())
        self.assertIn("Nghịch Thủy Hàn", out)
        self.assertEqual(len(_FakeSession.calls), 2)
        for url, kwargs in _FakeSession.calls:
            self.assertIn("wikipedia.org", url)
            self.assertIs(kwargs.get("allow_redirects"), False)

    def test_sec03_tran_byte_512kb_ap_cho_ca_hai_nguon(self):
        src = _src("services/web_research.py")
        self.assertIn("_WEB_FETCH_MAX_BYTES = 512 * 1024", src)
        self.assertEqual(src.count("resp.content.read(_WEB_FETCH_MAX_BYTES)"), 2)
        self.assertIn("json.loads(raw_bytes.decode(", src)


class TestTestSuiteIsolation(unittest.TestCase):
    def test_pkg01_log_va_backup_dir_nam_ngoai_cay_ma_nguon(self):
        root_resolved = ROOT.resolve()
        for path in (config.LOG_DIR, logger_setup.LOG_DIR, db_core.BACKUP_DIR):
            p = Path(path).resolve()
            self.assertNotEqual(p, root_resolved, f"{p} vẫn trỏ vào gốc dự án")
            self.assertNotIn(root_resolved, p.parents, f"{p} vẫn nằm trong cây mã nguồn")
        self.assertEqual(Path(logger_setup.LOG_DIR).resolve(), Path(config.LOG_DIR).resolve())
        self.assertEqual(Path(db_core.BACKUP_DIR).resolve(), Path(config.BACKUP_DIR).resolve())

    def test_pkg01_test_currency_va_migration_patch_backup_dir(self):
        for rel in ("tests/test_currency_keys.py", "tests/test_db_schema_migrations.py"):
            self.assertIn('patch.object(db_core, "BACKUP_DIR"', _src(rel), rel)


class TestPythonVersionAndDocs(unittest.TestCase):
    def test_ci01_dong_bo_python_312(self):
        self.assertIn("FROM python:3.12-slim", _src("Dockerfile"))
        self.assertIn('python-version: "3.12"', _src(".github/workflows/ci.yml"))
        pyproject = _src("pyproject.toml")
        self.assertIn('target-version = "py312"', pyproject)
        self.assertIn('python_version = "3.12"', pyproject)
        self.assertNotIn("python:3.11", _src("Dockerfile"))

    def test_doc01_docstring_migration_v12_den_v16(self):
        self.assertIn("v12–v16", _src("services/db_schema.py"))
        self.assertNotIn("v12–v14", _src("services/db_schema.py"))

    def test_doc02_readme_dung_so_khoi_except_exception(self):
        readme = _src("README.md")
        self.assertIn("97 → **31** khối", readme)
        self.assertIn("số đo hiện tại: 31 trong mã chạy", readme)

    def test_bak01_backup_source_zip_liet_ke_tuong_minh_data_sync_state(self):
        spec = importlib.util.spec_from_file_location("backup_source_zip_pha2", ROOT / "scripts/backup_source_zip.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        self.assertIn(".data_sync_state.json", _src("scripts/backup_source_zip.py"))
        self.assertTrue(mod.should_skip(".data_sync_state.json"))
        self.assertTrue(mod.should_skip("data/admin_panel_state.json"))
        self.assertIn(".data_sync_state.json", _src("scripts/backup_and_upload_drive.py"))
        self.assertIn(".data_sync_state.json", _src("scripts/backup_split.py"))


if __name__ == "__main__":
    unittest.main()
