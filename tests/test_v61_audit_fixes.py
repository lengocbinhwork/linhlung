"""Hồi quy cho các lỗi phát hiện khi áp Quy chuẩn Rà soát V6.1 (Pha 2).

Mỗi test khoá đúng hành vi gốc bị mất do thu hẹp `except` ở Giai đoạn 2:
- Bot thiếu quyền gửi (Forbidden/NotFound/HTTPException) vẫn phải fallback webhook.
- Một attachment lỗi (CDN hết hạn) chỉ bị bỏ qua, không làm sập cả tin nhắn.
- Payload web lạ (API trả list) không được làm chết task học.
- Ghi log phụ trợ (record_tx/save_game_round) không được làm hỏng lượt chơi.
"""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import asyncio
import pathlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import community.community_core as community_core
import community.community_games as community_games
import services.discord_sender as discord_sender
import services.media_extractor as media_extractor
import services.web_research as web_research

ROOT = pathlib.Path(__file__).resolve().parents[1]


class _FakeDiscordHTTPError(Exception):
    """Đứng thay discord.HTTPException/Forbidden/NotFound khi test không cài discord."""


class _FailingChannel:
    async def send(self, **kwargs):
        raise _FakeDiscordHTTPError("Missing Access")


class _FakeBotClient:
    def is_ready(self):
        return True

    def get_channel(self, channel_id):
        return _FailingChannel()


class _FakeWebhookResp:
    status = 204

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def text(self):
        return ""


class _FakeSession:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def post(self, *args, **kwargs):
        return _FakeWebhookResp()


class TestDiscordSenderFallback(unittest.TestCase):
    def _run(self, discord_errors):
        fake_discord = SimpleNamespace(
            AllowedMentions=lambda **kwargs: None,
            Object=lambda **kwargs: None,
            File=lambda path: path,
        )
        fake_aiohttp = SimpleNamespace(
            ClientSession=_FakeSession,
            ClientTimeout=lambda **kwargs: None,
        )
        fake_cfg = {"characters": {"char_1": {"name": "Jessica", "webhook": "https://example.test/hook"}}}

        async def _main():
            # Lock phải thuộc loop đang chạy để tránh dính loop của lần test trước.
            discord_sender.webhook_lock = asyncio.Lock()
            discord_sender.last_webhook_sent_ts = 0.0
            discord_sender._DEAD_WEBHOOK_UNTIL.clear()
            with patch.object(discord_sender, "discord", fake_discord), \
                 patch.object(discord_sender, "aiohttp", fake_aiohttp), \
                 patch.object(discord_sender, "DISCORD_ERRORS", discord_errors), \
                 patch.object(discord_sender, "get_characters_config", lambda: fake_cfg), \
                 patch.object(discord_sender, "get_bot_client", lambda key: _FakeBotClient()), \
                 patch.object(discord_sender, "send_bot_log_throttled", _noop):
                return await discord_sender.send_webhook("char_1", "xin chào")

        return asyncio.run(_main())

    def test_loi_quyen_discord_van_fallback_webhook(self):
        self.assertTrue(self._run((_FakeDiscordHTTPError,)))

    def test_loi_discord_khong_nam_trong_nhom_van_no_ra(self):
        # Chứng minh test trên thực sự kiểm tra nhóm DISCORD_ERRORS, không phải may mắn.
        with self.assertRaises(_FakeDiscordHTTPError):
            self._run(())


async def _noop(*args, **kwargs):
    return None


class _FakeAttachment:
    def __init__(self, filename="a.png", content_type="image/png", fail=False):
        self.filename = filename
        self.content_type = content_type
        self.size = 128
        self.fail = fail

    async def read(self):
        if self.fail:
            raise _FakeDiscordHTTPError("404 Not Found")
        return b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class TestMediaAttachmentIsolation(unittest.TestCase):
    def test_mot_anh_loi_khong_lam_sap_tin_nhan(self):
        message = SimpleNamespace(
            attachments=[
                _FakeAttachment("hong.png", fail=True),
                _FakeAttachment("tot.png"),
            ]
        )

        async def _main():
            with patch.object(media_extractor, "DISCORD_ERRORS", (_FakeDiscordHTTPError,)):
                return await media_extractor.collect_image_attachments(message)

        images = asyncio.run(_main())
        self.assertEqual([img["filename"] for img in images], ["tot.png"])


class _FakeContent:
    def __init__(self, data: bytes):
        self._data = data

    async def read(self, n: int = -1):
        return self._data


class _FakeWikiResp:
    def __init__(self, payload):
        self.status = 200
        self._payload = payload
        self.headers = {}
        self.content = _FakeContent(b"")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self, content_type=None):
        return self._payload


class _FakeSearchSession:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def get(self, url, **kwargs):
        if "wikipedia.org" in url:
            # API trả list thay vì dict -> AttributeError khi .get("query").
            return _FakeWikiResp(["unexpected", "payload"])
        return _FakeWikiResp({})


class TestWebResearchBadPayload(unittest.TestCase):
    def test_payload_khong_phai_dict_khong_lam_chet_task(self):
        fake_aiohttp = SimpleNamespace(
            ClientSession=_FakeSearchSession,
            ClientTimeout=lambda **kwargs: None,
        )

        async def _main():
            with patch.object(web_research, "aiohttp", fake_aiohttp):
                return await web_research._public_web_search_async("Nghịch Thủy Hàn")

        self.assertEqual(asyncio.run(_main()), "")


class _DummyConn:
    def execute(self, *args, **kwargs):
        return None


class _DummyCtx:
    def __enter__(self):
        return _DummyConn()

    def __exit__(self, *exc):
        return False


class TestAuxiliaryDbWrites(unittest.TestCase):
    def test_record_tx_voi_amount_khong_hop_le_khong_no_ra(self):
        with patch.object(community_core, "_connect", lambda: _DummyCtx()):
            community_core.record_tx("1", "bet", None, 0)  # type: ignore[arg-type]

    def test_save_game_round_voi_bets_khong_serializable_khong_no_ra(self):
        with patch.object(community_games, "_connect", lambda: _DummyCtx()):
            community_games.save_game_round("r1", 1, [1, 2, 3], 6, "ok", {"bad": object()})  # type: ignore[dict-item]


class TestSourceInvariants(unittest.TestCase):
    def _src(self, rel: str) -> str:
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_fallback_webhook_bat_ca_hai_nhom_loi(self):
        src = self._src("services/discord_sender.py")
        self.assertIn("except NET_ERRORS + DISCORD_ERRORS as be:", src)

    def test_attachment_bat_ca_hai_nhom_loi(self):
        src = self._src("services/media_extractor.py")
        self.assertIn("except NET_ERRORS + DISCORD_ERRORS as e:", src)
        self.assertIn("Image.DecompressionBombError", src)

    def test_usage_lenh_cuoc_khong_bi_cham_doi(self):
        src = self._src("economy/economy_router.py")
        # 3 usage truyền vào _handle_simple_bet KHÔNG được tự thêm dấu chấm
        # (helper đã thêm "."), tránh in ra "...<số>.."
        for tail in ("nai> <số>`", "ngua|sap> <số>`", "thap> <số>`"):
            self.assertNotIn(tail + '."', src)
        self.assertEqual(src.count("_handle_simple_bet("), 4)

    def test_thu_muc_runtime_co_san_cho_bind_mount(self):
        # Docker bind-mount thư mục thiếu sẽ tạo bằng root -> botuser không ghi được.
        for name in ("backups", "chat_logs"):
            self.assertTrue((ROOT / name / ".gitkeep").is_file(), msg=f"thiếu {name}/.gitkeep")
        gi = self._src(".gitignore")
        self.assertIn("!backups/.gitkeep", gi)
        self.assertIn("!chat_logs/.gitkeep", gi)

    def test_web_search_gather_giu_ket_qua_ngon_ngu_con_lai(self):
        src = self._src("services/web_research.py")
        block = src[src.index("wiki_results = await asyncio.gather("):]
        self.assertIn("return_exceptions=True", block[:400])


class TestV61Dot2Invariants(unittest.TestCase):
    """Chốt các bản vá đợt 2 (rà soát V6.1 trên mã bảng nút + CI)."""

    def _src(self, rel: str) -> str:
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_khong_goi_taixiu_view_voi_tham_so_la(self):
        # _make_taixiu_view(channel) chỉ nhận 1 tham số: thêm private=True là TypeError lúc bấm nút.
        src = self._src("core/game_hub_panel.py")
        self.assertNotIn("_make_taixiu_view(channel,", src)
        self.assertIn("_make_taixiu_view(channel)", src)

    def test_gitignore_phu_state_runtime_cua_bang(self):
        gi = self._src(".gitignore")
        self.assertIn("data/*_state.json", gi)

    def test_script_backup_doc_ca_backup_dir(self):
        for rel in ("scripts/backup_source_zip.py", "scripts/backup_and_upload_drive.py"):
            src = self._src(rel)
            self.assertIn('os.getenv("BACKUP_OUT_DIR")', src)
            self.assertIn('os.getenv("BACKUP_DIR")', src)

    def test_admin_panel_khong_con_snowflake_that_trong_placeholder(self):
        src = self._src("core/admin_panel.py")
        self.assertNotIn("1540727350851805184", src)

    def test_deploy_panel_co_khoa_tuan_tu(self):
        src = self._src("shared/panel_publisher.py")
        self.assertIn("_deploy_lock(", src)
        self.assertIn("async with _deploy_lock(", src)


if __name__ == "__main__":
    unittest.main()
