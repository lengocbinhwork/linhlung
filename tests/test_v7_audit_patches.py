"""Unit tests verifying V7 audit patches (pending_bets recovery, race lock, WAL loop, SSRF async, emoji ID, 400 regex, VN TZ)."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import asyncio
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

import core.ai_engine as ai_engine
import services.db_core as db_core
import economy.economy_plus as ep
import community.game_panels as gp
import services.media_extractor as me
import economy.stock_ui as stock_ui


class TestV7AuditPatches(unittest.TestCase):
    def test_v7_01_03_bot_wires_recovery_and_wal_maintenance(self):
        bot_src = Path("core/bot.py").read_text(encoding="utf-8")
        self.assertIn("refund_stale_pending_bets", bot_src)
        self.assertIn("wal_maintenance_loop", bot_src)
        self.assertIn('("wal_maintenance_loop", wal_maintenance_loop)', bot_src)

    def test_v7_02_game_panels_concurrent_bet_and_pending_bet_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            test_db = os.path.join(tmp, "v7_panels.db")
            with patch.object(db_core, "DB_PATH", test_db), patch.object(ep, "DB_PATH", test_db, create=True):
                db_core.init_db()
                ep.add_currency("u_race", "Tester", "nganphieu", 1000)
                round_state = {
                    "active": True,
                    "round_id": "v7r001",
                    "game_key": "giaothong",
                    "bets": {},
                }

                def _try_bet(_i):
                    return gp.place_round_bet(round_state, "u_race", "Tester", "xanh", 400)

                with ThreadPoolExecutor(max_workers=6) as pool:
                    results = list(pool.map(_try_bet, range(6)))

                successes = [r for r in results if r[0]]
                self.assertEqual(len(successes), 1, f"Expected exactly 1 bet to succeed, got {results}")

                conn = sqlite3.connect(test_db)
                try:
                    bal = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = 'u_race'").fetchone()[0]
                    pending = conn.execute("SELECT round_id, game_type, amount FROM pending_bets WHERE discord_id = 'u_race'").fetchall()
                    self.assertEqual(bal, 700)  # 100 starting balance + 1000 - 400 bet
                    self.assertEqual(pending, [("v7r001", "giaothong", 400)])
                finally:
                    conn.close()

                # Decimal payout check (400 * 1.9 = 760)
                lines = gp.settle_traffic_round(round_state, "xanh")
                self.assertEqual(len(lines), 1)
                self.assertIn("+360", lines[0])

    def test_v7_04_refund_stale_covers_all_currencies(self):
        """T06 thay đổi hành vi: pending_bet loại tiền khác cũng được hoàn (trước chỉ xu/kct)."""
        with tempfile.TemporaryDirectory() as tmp:
            test_db = os.path.join(tmp, "v7_non_xu.db")
            with patch.object(db_core, "DB_PATH", test_db):
                db_core.init_db()
                db_core.record_pending_bet("r_gem", "custom", "u_gem", 5, "Alice", currency="vanngocmay")
                conn = sqlite3.connect(test_db)
                try:
                    conn.execute("UPDATE pending_bets SET created_ts = ?", (time.time() - 300.0,))
                    conn.commit()
                finally:
                    conn.close()

                refunded = db_core.refund_stale_pending_bets(max_age_sec=60.0)
                self.assertEqual(len(refunded), 1)
                self.assertEqual(refunded[0]["currency"], "vanngocmay")
                conn = sqlite3.connect(test_db)
                try:
                    left = conn.execute("SELECT COUNT(*) FROM pending_bets WHERE round_id = 'r_gem'").fetchone()[0]
                    rubies = conn.execute(
                        "SELECT rubies FROM economy_wallets WHERE discord_id = 'u_gem'"
                    ).fetchone()[0]
                    self.assertEqual(left, 0)
                    self.assertEqual(int(rubies), 5)
                finally:
                    conn.close()

    def test_v7_07_fetch_custom_emoji_bytes_rejects_invalid_id(self):
        for bad_id in ("../etc/passwd", "12345?foo=bar", "abc123456789012345", ""):
            res = asyncio.run(me.fetch_custom_emoji_bytes(bad_id))
            self.assertIsNone(res, f"Should reject invalid emoji_id: {bad_id!r}")

    def test_v7_09_ai_engine_stops_retry_on_400_colon(self):
        fake_client = MagicMock()
        fake_client.models.generate_content.side_effect = Exception("HTTP 400: invalid media payload")
        chars_mock = {
            "characters": {
                "char_1": {
                    "name": "Jessica",
                    "prompt": "Test",
                    "client": fake_client,
                }
            }
        }
        fake_types = MagicMock()
        fake_types.GenerateContentConfig.return_value = "cfg"
        with patch.object(ai_engine, "get_characters_config", return_value=chars_mock), \
             patch.object(ai_engine, "get_cached_gemini_clients", return_value=[(1, 1, fake_client)]), \
             patch.object(ai_engine, "FALLBACK_MODELS", ["m1", "m2"]), \
             patch.object(ai_engine, "types", fake_types):
            with self.assertRaises(RuntimeError) as ctx:
                ai_engine.generate_reply_sync("char_1", "hello")
            self.assertIn("400 INVALID_ARGUMENT", str(ctx.exception))
            self.assertEqual(fake_client.models.generate_content.call_count, 1)

    def test_v7_10_stock_ui_format_tick_uses_vn_tz(self):
        # Unix epoch 0 is 1970-01-01 00:00:00 UTC -> 07:00 UTC+7 (Vietnam)
        self.assertEqual(stock_ui._format_tick(0.0, "1h"), "07:00")
        self.assertEqual(stock_ui._format_tick(0.0, "1d"), "07:00")


if __name__ == "__main__":
    unittest.main()
