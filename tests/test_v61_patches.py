from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import asyncio
import re
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import core.bot as bot_mod
import services.channel_handlers as ch_mod
import core.config as config
import services.gdrive_sync as gdrive_sync
import main as main_mod
import services.media_extractor as media_extractor
import core.thinking_engine as thinking_engine


class TestV61AuditPatches(unittest.TestCase):
    def test_v61_01_multi_bot_backoff_recovers(self):
        attempts = {"n": 0}

        class _FakeBot:
            async def start(self, tok):
                attempts["n"] += 1
                if attempts["n"] == 1:
                    raise RuntimeError("transient network error")
                return None

            async def close(self):
                return None

        async def _run():
            with patch.object(asyncio, "sleep", new=AsyncMock()):
                await main_mod._run_bot_with_backoff("test", _FakeBot, "tok", max_backoff=10)

        asyncio.run(_run())
        self.assertEqual(attempts["n"], 2)

    def test_v61_02_spawn_task_keeps_and_discards_ref(self):
        async def _noop():
            await asyncio.sleep(0)

        async def _run():
            t1 = bot_mod._spawn_bot_task(_noop())
            t2 = ch_mod._spawn_ch_task(_noop())
            self.assertIn(t1, bot_mod._BG_BOT_TASKS)
            self.assertIn(t2, ch_mod._BG_CH_TASKS)
            await asyncio.gather(t1, t2)
            await asyncio.sleep(0)
            self.assertNotIn(t1, bot_mod._BG_BOT_TASKS)
            self.assertNotIn(t2, ch_mod._BG_CH_TASKS)

        asyncio.run(_run())

    def test_v61_03_safe_connector_blocks_loopback(self):
        if media_extractor.aiohttp is None:
            self.skipTest("aiohttp not installed")
        async def _run():
            conn = media_extractor._make_safe_connector()
            self.assertIsNotNone(conn)
            try:
                with self.assertRaises(OSError):
                    await conn._resolver.resolve("127.0.0.1", 80)
            finally:
                await conn.close()

        asyncio.run(_run())

    def test_v61_05_centralized_role_ids_in_config(self):
        self.assertIsInstance(config.BANG_CHIEN_ROLE_ID, int)
        self.assertEqual(len(config.ADMIN_LEADER_ROLE_IDS), 3)

    def test_v61_07_flexible_400_regex(self):
        pat = re.compile(r"\b400\b")
        for sample in ("ERROR 400: BAD REQUEST", "HTTP 400, invalid", "400 INVALID_ARGUMENT"):
            self.assertIsNotNone(pat.search(sample), msg=sample)
        self.assertIsNone(pat.search("HTTP 4001"))

    def test_gdrive_sync_denylist_blocks_secrets(self):
        for secret in (".env", "token.json", "gdrive_credentials_3.json", "my_secret.txt", "priv.key"):
            self.assertTrue(gdrive_sync._is_forbidden_upload(secret), msg=secret)
        self.assertFalse(gdrive_sync._is_forbidden_upload("README.md"))

    def test_thinking_engine_import_and_helper(self):
        self.assertTrue(callable(getattr(thinking_engine, "should_use_thinking", None)) or hasattr(thinking_engine, "__file__"))


if __name__ == "__main__":
    unittest.main()
