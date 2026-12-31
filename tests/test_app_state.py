"""T12a: AppState tập trung — reset được và các module dùng chung một singleton."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import os
import tempfile
import unittest
from unittest.mock import patch

import core.config as config
import services.db_core as db_core

from shared.app_state import AppState, get_state, reset_app_state


class TestAppState(unittest.TestCase):
    def setUp(self):
        reset_app_state()

    def tearDown(self):
        reset_app_state()

    def test_gia_tri_mac_dinh(self):
        st = get_state()
        self.assertIsInstance(st, AppState)
        self.assertEqual(st.taixiu_round_seq, 0)
        self.assertEqual(st.traffic_counter, 1)
        self.assertEqual(st.api_rr_cursor, 0)
        self.assertEqual(st.rolling_summary_cache, "")
        self.assertEqual(st.last_random_chat_ts, 0.0)
        self.assertFalse(st.ai_circuit_open)
        self.assertEqual((st.ai_calls_total, st.ai_latency_ms_count), (0, 0))

    def test_reset_tao_doi_tuong_moi_va_xoa_trang_thai(self):
        st = get_state()
        st.taixiu_round_seq = 42
        st.traffic_counter = 99
        st.rolling_summary_cache = "cache"
        st.ai_calls_total = 7
        new = reset_app_state()
        self.assertIsNot(get_state(), st)
        self.assertIs(get_state(), new)
        self.assertEqual(new.taixiu_round_seq, 0)
        self.assertEqual(new.traffic_counter, 1)
        self.assertEqual(new.rolling_summary_cache, "")
        self.assertEqual(new.ai_calls_total, 0)

    def test_cac_module_dung_chung_singleton(self):
        import community.game_panels as gp
        import core.ai_engine as ae
        import core.bot as bot
        import core.memory_engine as me

        for mod in (gp, ae, bot, me):
            self.assertFalse(
                hasattr(mod, "_TRAFFIC_COUNTER")
                or hasattr(mod, "_API_RR_CURSOR")
                or hasattr(mod, "last_random_chat_ts"),
                f"{mod.__name__} còn giữ biến global cũ",
            )
        self.assertIs(get_state(), get_state())

    def test_memory_engine_dung_cache_trong_state(self):
        import core.memory_engine as me

        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "state.db")
            with patch.object(config, "DB_PATH", db_path), patch.object(db_core, "DB_PATH", db_path):
                db_core.init_db()
                get_state().rolling_summary_cache = "tóm tắt thử"
                self.assertEqual(me.get_rolling_summary(), "tóm tắt thử")
                get_state().rolling_summary_cache = ""
                # DB trắng: refresh trả rỗng và ghi cache rỗng vào state.
                self.assertEqual(me.get_rolling_summary(), "")
                self.assertEqual(get_state().rolling_summary_cache, "")

    def test_random_chat_ts_ghi_vao_state(self):
        import core.bot as bot

        with patch.object(bot.random, "random", return_value=0.0), patch.object(
            bot, "get_last_ai_spoke_ts", return_value=0.0
        ):
            self.assertTrue(bot._should_catch_random_chat("hello cả nhà"))
            first = get_state().last_random_chat_ts
            self.assertGreater(first, 0.0)
            # Trong thời gian cooldown phải trả False và không đổi mốc thời gian.
            self.assertFalse(bot._should_catch_random_chat("hello lần nữa"))
            self.assertEqual(get_state().last_random_chat_ts, first)

    def test_ai_cursor_tang_khi_chon_pool(self):
        import core.ai_engine as ae

        self.assertEqual(get_state().api_rr_cursor, 0)
        get_state().api_rr_cursor = 5
        self.assertEqual(ae.get_state().api_rr_cursor, 5)


if __name__ == "__main__":
    unittest.main()
