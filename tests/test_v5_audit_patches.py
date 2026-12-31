from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
from pathlib import Path
import asyncio
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import community.community_features as cf
import services.db_core as db_core
import economy.economy_plus as ep
import community.game_panels as gp
import services.media_extractor as me


class _FakeChannel:
    def __init__(self, cid: int = 999001):
        self.id = cid
        self.sent: list[str] = []

    async def send(self, content=None, **kwargs):
        self.sent.append(str(content or ""))
        msg = MagicMock()
        msg.edit = AsyncMock()
        return msg


class _FakeStreamContent:
    def __init__(self, chunks: list[bytes]):
        self._chunks = chunks

    async def iter_chunked(self, size: int):
        for ch in self._chunks:
            yield ch


class _FakeResponse:
    def __init__(self, chunks: list[bytes], headers: dict | None = None, status: int = 200):
        self.status = status
        self.headers = headers or {}
        self.content = _FakeStreamContent(chunks)


class TestV5AuditPatches(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test_v5.db")
        self._orig_db = db_core.DB_PATH
        db_core.DB_PATH = self.db_path
        db_core.init_db()
        cf._TAIXIU_ROUNDS.clear()
        cf._TAIXIU_COOLDOWN_UNTIL.clear()
        gp._ACTIVE_ROUNDS.clear()

    def tearDown(self):
        db_core.DB_PATH = self._orig_db
        cf._TAIXIU_ROUNDS.clear()
        cf._TAIXIU_COOLDOWN_UNTIL.clear()
        gp._ACTIVE_ROUNDS.clear()
        self.tmp.cleanup()

    def test_f01_concurrent_taixiu_double_bet_prevented(self):
        cf.add_coins("u1", 1000, "User1")
        ch = _FakeChannel(cid=777111)

        async def _run():
            with patch.object(cf, "_run_taixiu_round", new=AsyncMock()):
                r1, r2 = await asyncio.gather(
                    cf._place_taixiu_bet(ch, "u1", "User1", "tai", 200),
                    cf._place_taixiu_bet(ch, "u1", "User1", "xiu", 200),
                )
            return r1, r2

        r1, r2 = asyncio.run(_run())
        ok_count = int(r1[0]) + int(r2[0])
        self.assertEqual(ok_count, 1, f"Expected exactly 1 accepted bet, got {r1[0]}, {r2[0]}")
        w = cf.get_or_create_wallet("u1", "User1")
        self.assertEqual(int(w["balance"]), 900)  # 100 default + 1000 - 200 = 900

    def test_f01_concurrent_taixiu_two_users_same_round(self):
        cf.add_coins("u1", 1000, "User1")
        cf.add_coins("u2", 1000, "User2")
        ch = _FakeChannel(cid=777222)

        async def _run():
            with patch.object(cf, "_run_taixiu_round", new=AsyncMock()):
                r1, r2 = await asyncio.gather(
                    cf._place_taixiu_bet(ch, "u1", "User1", "tai", 100),
                    cf._place_taixiu_bet(ch, "u2", "User2", "xiu", 150),
                )
            return r1, r2

        r1, r2 = asyncio.run(_run())
        self.assertTrue(r1[0] and r2[0])
        active = cf._TAIXIU_ROUNDS.get(777222)
        self.assertIsNotNone(active)
        self.assertIn("u1", active["bets"])
        self.assertIn("u2", active["bets"])

    def test_f02_bounded_bytes_and_ssrf_block(self):
        async def _run():
            resp_ok = _FakeResponse([b"abc", b"def"], headers={"Content-Length": "6"})
            self.assertEqual(await me._read_bounded_bytes(resp_ok, 10), b"abcdef")
            resp_big_hdr = _FakeResponse([b"x"], headers={"Content-Length": "999999"})
            self.assertIsNone(await me._read_bounded_bytes(resp_big_hdr, 10))
            resp_big_stream = _FakeResponse([b"123456", b"789012"])
            self.assertIsNone(await me._read_bounded_bytes(resp_big_stream, 10))

            msg = MagicMock()
            st = MagicMock()
            st.url = "http://127.0.0.1:8000/secret.png"
            st.id = "1"
            msg.stickers = [st]
            with patch.object(me, "aiohttp", MagicMock()) as mock_aio:
                out = await me.fetch_sticker_and_gif_bytes(msg, [], ["http://169.254.169.254/latest/meta-data/"])
                self.assertEqual(out, [])
                mock_aio.ClientSession.return_value.__aenter__.return_value.get.assert_not_called()

        asyncio.run(_run())

    def test_f04_create_red_envelope_atomic_rollback(self):
        ep.add_currency("u_lx", "LixiCreator", "nganphieu", 500)
        bal_before = ep.get_multi_wallet("u_lx", "LixiCreator")["nganphieu"]

        with patch.object(ep, "_gen_short_id", side_effect=RuntimeError("simulated insert failure")):
            with self.assertRaises(RuntimeError):
                ep.create_red_envelope("u_lx", "LixiCreator", 200, slots=2)

        bal_after = ep.get_multi_wallet("u_lx", "LixiCreator")["nganphieu"]
        self.assertEqual(bal_after, bal_before, "Balance must roll back when red_envelope insert fails")

    def test_f05_game_panel_cleans_active_round_on_error(self):
        ch = _FakeChannel(cid=888333)
        calls = {"n": 0}

        async def _flaky_send(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                m = MagicMock()
                m.edit = AsyncMock()
                return m
            raise RuntimeError("Discord HTTP error during settle")

        ch.send = _flaky_send

        async def _run():
            with patch.object(gp, "_ROUND_DURATION_SEC", 0.01):
                await gp._launch_panel(ch, "baucua")
                self.assertIn(("baucua", 888333), gp._ACTIVE_ROUNDS)
                await asyncio.sleep(0.1)
                self.assertNotIn(("baucua", 888333), gp._ACTIVE_ROUNDS)

        asyncio.run(_run())

    def test_f06_create_db_backup_atomic_preserves_old(self):
        dest = os.path.join(self.tmp.name, "backup.db")
        ok = db_core.create_db_backup(dest)
        self.assertTrue(ok)
        self.assertTrue(os.path.exists(dest))
        self.assertFalse(os.path.exists(f"{dest}.tmp"))
        old_size = os.path.getsize(dest)
        self.assertGreater(old_size, 0)

        fake_src = MagicMock()
        fake_src.__enter__.return_value = fake_src
        fake_src.backup.side_effect = sqlite3.OperationalError("disk full")
        with patch.object(db_core, "_connect", return_value=fake_src):
            ok2 = db_core.create_db_backup(dest)
        self.assertFalse(ok2)
        self.assertTrue(os.path.exists(dest))
        self.assertEqual(os.path.getsize(dest), old_size)
        self.assertFalse(os.path.exists(f"{dest}.tmp"))


    def test_v1_v2_dynamic_sync_lists_complete(self):
        import core.config as config
        for mod in ("economy/economy_plus.py", "community/game_panels.py", "community/game_ui.py", "economy/job_ui.py", "economy/stock_ui.py"):
            self.assertIn(mod, config.CODE_WATCH_FILES)
        self.assertNotIn("test_gemini_keys.py", config.CODE_WATCH_FILES)
        for forbidden in config.FORBIDDEN_UPLOAD_NAMES:
            self.assertNotIn(forbidden, config.CODE_WATCH_FILES)
            self.assertNotIn(forbidden, config.DATA_SYNC_FILES)
        ky_ngo = [x for x in config.DATA_SYNC_FILES if x.startswith("data/ky_ngo/")]
        nhan_gian = [x for x in config.DATA_SYNC_FILES if x.startswith("data/nhan_gian/")]
        self.assertEqual(len(ky_ngo), 17)
        self.assertEqual(len(nhan_gian), 16)
        # 42 tệp dữ liệu tĩnh + data/custom_media/media_index.json; 4 tệp trạng thái
        # runtime (admin_panel/gamehub/lookuphub *_state.json) đã bị loại khỏi danh sách sync.
        self.assertGreaterEqual(len(config.DATA_SYNC_FILES), 42)
        self.assertFalse([x for x in config.DATA_SYNC_FILES if x.endswith("_state.json")])

    def test_characters_json_prompt_clean_encoding(self):
        raw = Path("data/characters.json").read_text(encoding="utf-8")
        # Mốc kiểm tra mã hoá: câu tiếng Việt có dấu trong prompt mới của Mị Tỷ.
        self.assertIn("không đổi vai vế giữa chừng", raw)
        self.assertIn("Mị Tỷ", raw)
        self.assertNotIn("\ufffd", raw)
        self.assertNotIn("ngữ cnh", raw)

    def test_v7_v8_logger_setup_and_scripts_dir(self):
        import core.logger_setup as logger_setup
        lg = logger_setup.get_logger("test_v5")
        self.assertIsNotNone(lg)
        self.assertFalse(Path("test_gemini_keys.py").exists())
        self.assertTrue(Path("scripts/test_gemini_keys.py").is_file())
        self.assertTrue(Path(".github/workflows/ci.yml").is_file())

if __name__ == "__main__":
    unittest.main()
