"""Kiểm thử nâng cấp AI Engine (Schema v14): client.aio, cooldown SQLite, cache ngắn và giới hạn token/ngày theo kênh."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import core.ai_engine as ai_engine
import services.ai_quota_store as quota
import services.db_core as db_core


class TestAiEngineV14(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "ai_v14.db")
        self._p = patch.object(db_core, "DB_PATH", self.db_path)
        self._p.start()
        db_core.close_all_connections()
        db_core.init_db()
        ai_engine._API_KEY_COOLDOWN_UNTIL.clear()

    def tearDown(self):
        ai_engine._API_KEY_COOLDOWN_UNTIL.clear()
        db_core.close_all_connections()
        self._p.stop()
        self._tmp.cleanup()

    def test_v13_to_v14_migration_creates_backup_and_tables(self):
        legacy = os.path.join(self._tmp.name, "legacy_v13.db")
        tmp_bdir = os.path.join(self._tmp.name, "backups")
        with patch.object(db_core, "DB_PATH", legacy), patch.object(db_core, "BACKUP_DIR", tmp_bdir):
            db_core.close_all_connections()
            db_core.init_db()
            with db_core._connect() as c:
                c.execute("DROP TABLE IF EXISTS api_key_cooldowns;")
                c.execute("DROP TABLE IF EXISTS ai_channel_usage_daily;")
                c.execute("DROP TABLE IF EXISTS ai_reply_cache;")
                c.execute("PRAGMA user_version = 13;")
            db_core.close_all_connections()
            db_core.init_db()
            self.assertGreaterEqual(int(db_core.get_pragma_status()["user_version"]), 14)
            with db_core._connect() as c:
                names = {r["name"] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertTrue({"api_key_cooldowns", "ai_channel_usage_daily", "ai_reply_cache"}.issubset(names))
        backups = list((Path(self._tmp.name) / "backups").glob("pre_v*.db"))
        self.assertGreaterEqual(len(backups), 1)

    def test_sqlite_cooldown_persists_across_ram_clear(self):
        cli = SimpleNamespace(_api_key="test-secret-key-123")
        fp = quota.get_key_fingerprint(cli)
        self.assertNotIn("test-secret-key-123", fp)
        quota.set_key_cooldown(fp, 120.0, reason="429")
        ai_engine._API_KEY_COOLDOWN_UNTIL.clear()
        self.assertGreater(quota.get_key_cooldown_until(fp), 0.0)
        health = ai_engine.get_api_key_health(total_keys=2)
        self.assertEqual(health["cooling"], 1)
        self.assertEqual(health["healthy"], 1)

    def test_reply_cache_hit_and_expiry(self):
        ck = quota.build_reply_cache_key("char_1", "Chào muội", False, "", "", "")
        quota.set_cached_reply(ck, "char_1", "Muội chào tỷ ạ!", ttl_sec=60.0)
        self.assertEqual(quota.get_cached_reply(ck), "Muội chào tỷ ạ!")
        quota.set_cached_reply(ck, "char_1", "Hết hạn rồi", ttl_sec=0.01)
        import time
        time.sleep(0.03)
        self.assertIsNone(quota.get_cached_reply(ck))

    def test_channel_daily_token_limit(self):
        quota.record_channel_token_usage("111", 500)
        allowed1, used1, lim1 = quota.check_channel_token_budget("111", daily_limit=400)
        self.assertFalse(allowed1)
        self.assertEqual(used1, 500)
        self.assertEqual(lim1, 400)
        allowed2, used2, _ = quota.check_channel_token_budget("222", daily_limit=400)
        self.assertTrue(allowed2)
        self.assertEqual(used2, 0)

    def test_generate_reply_async_uses_native_client_aio_and_caches(self):
        fake_resp = SimpleNamespace(text="Chào tỷ, hôm nay Biện Kinh trời đẹp lắm.")
        fake_aio_gen = AsyncMock(return_value=fake_resp)
        fake_client = SimpleNamespace(
            _api_key="k_aio_test_1",
            aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_aio_gen)),
            models=SimpleNamespace(generate_content=MagicMock()),
        )
        fake_chars = {"characters": {"char_1": {"name": "Jessica", "prompt": "sys", "client": fake_client}}}
        fake_types = SimpleNamespace(
            GenerateContentConfig=lambda **kw: kw,
            ThinkingConfig=lambda **kw: kw,
            Part=SimpleNamespace(from_bytes=lambda **kw: kw),
        )
        with (
            patch.object(ai_engine, "types", fake_types),
            patch.object(ai_engine, "get_characters_config", return_value=fake_chars),
            patch.object(ai_engine, "get_cached_gemini_clients", return_value=[(0, 1, fake_client)]),
            patch.object(ai_engine, "build_thinking_context", return_value=""),
            patch.object(ai_engine, "format_history", return_value=""),
            patch.object(ai_engine, "record_api_usage"),
        ):
            r1 = asyncio.run(ai_engine.generate_reply_async("char_1", "Hỏi thời tiết", target_channel_id=999))
            r2 = asyncio.run(ai_engine.generate_reply_async("char_1", "Hỏi thời tiết", target_channel_id=999))
        self.assertTrue(r1)
        self.assertEqual(r1, r2)
        # Gọi lần 2 lấy từ cache SQLite nên client.aio chỉ được gọi đúng 1 lần
        self.assertEqual(fake_aio_gen.await_count, 1)
        fake_client.models.generate_content.assert_not_called()

    def test_generate_reply_async_falls_back_when_no_aio(self):
        fake_resp = SimpleNamespace(text="Đáp từ sync fallback.")
        fake_sync_gen = MagicMock(return_value=fake_resp)
        fake_client = SimpleNamespace(
            _api_key="k_sync_fallback_1",
            models=SimpleNamespace(generate_content=fake_sync_gen),
        )
        fake_chars = {"characters": {"char_1": {"name": "Jessica", "prompt": "sys", "client": fake_client}}}
        fake_types = SimpleNamespace(
            GenerateContentConfig=lambda **kw: kw,
            ThinkingConfig=lambda **kw: kw,
            Part=SimpleNamespace(from_bytes=lambda **kw: kw),
        )
        with (
            patch.object(ai_engine, "types", fake_types),
            patch.object(ai_engine, "get_characters_config", return_value=fake_chars),
            patch.object(ai_engine, "get_cached_gemini_clients", return_value=[(0, 1, fake_client)]),
            patch.object(ai_engine, "build_thinking_context", return_value=""),
            patch.object(ai_engine, "format_history", return_value=""),
            patch.object(ai_engine, "record_api_usage"),
        ):
            r1 = asyncio.run(ai_engine.generate_reply_async("char_1", "Kiểm tra fallback", target_channel_id=888))
        self.assertTrue(r1)
        self.assertEqual(fake_sync_gen.call_count, 1)


if __name__ == "__main__":
    unittest.main()
