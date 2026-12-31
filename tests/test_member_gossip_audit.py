from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import os
import pathlib
import sqlite3
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import services.db_core as db_core
import core.memory_engine as memory_engine


class TestMemberGossipAndAuditFixes(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db = db_core.DB_PATH
        db_core.DB_PATH = os.path.join(self._tmp.name, "audit_test.db")
        db_core.init_db()

    def tearDown(self):
        db_core.DB_PATH = self._orig_db
        self._tmp.cleanup()

    def test_member_profiles_discord_id_index_exists(self):
        with sqlite3.connect(db_core.DB_PATH) as conn:
            rows = conn.execute("PRAGMA index_list('member_profiles')").fetchall()
            idx_names = {r[1] for r in rows}
        self.assertIn("idx_member_profiles_discord_id", idx_names)

    def test_on_member_update_arg_order_not_swapped(self):
        bot_src = (ROOT / "core/bot.py").read_text(encoding="utf-8") + "\n" + (ROOT / "core/bot_message_service.py").read_text(encoding="utf-8")
        self.assertIn(
            "upsert_member_profile, dname, str(after.id), roles_str",
            bot_src,
        )
        self.assertNotIn(
            "upsert_member_profile, str(after.id), dname, roles_str",
            bot_src,
        )
        ok = memory_engine.upsert_member_profile("Minh", "1234567890", "Huyết Hà | Thành viên")
        self.assertTrue(ok)
        prof = memory_engine.get_member_profile_by_id("1234567890")
        self.assertIsNotNone(prof)
        self.assertEqual(prof["display_name"], "Minh")
        self.assertEqual(prof["discord_id"], "1234567890")
        self.assertEqual(prof["sect"], "Huyết Hà")

    def test_profile_doi_ten_khong_tao_dong_trung(self):
        """Đổi tên hiển thị: tra theo discord_id để cập nhật đúng hồ sơ, không sinh hồ sơ thứ hai."""
        self.assertTrue(memory_engine.upsert_member_profile("Minh", "1234567890", "Huyết Hà | Thành viên"))
        self.assertTrue(memory_engine.upsert_member_profile("Minh Mới", "1234567890", "Huyết Hà | Thành viên"))
        with sqlite3.connect(db_core.DB_PATH) as conn:
            rows = conn.execute("SELECT discord_id, canonical_name, display_name FROM member_profiles").fetchall()
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0], ("1234567890", "minh mới", "Minh Mới"))

    def test_profile_bo_sung_discord_id_cho_ban_ghi_cu(self):
        """Hồ sơ cũ chỉ có tên: vẫn khớp theo canonical_name và được điền discord_id."""
        with sqlite3.connect(db_core.DB_PATH) as conn:
            conn.execute(
                "INSERT INTO member_profiles (canonical_name, display_name, discord_id) VALUES ('lan', 'Lan', '')"
            )
        self.assertTrue(memory_engine.upsert_member_profile("Lan", "9876543210", "Tố Vấn | Thành viên"))
        with sqlite3.connect(db_core.DB_PATH) as conn:
            rows = conn.execute("SELECT discord_id, canonical_name, sect FROM member_profiles").fetchall()
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0][0], "9876543210")
        self.assertEqual(rows[0][1], "lan")
        self.assertEqual(rows[0][2], "Tố Vấn")

    def test_profile_trung_ten_khac_discord_id_khong_tao_dong_thu_hai(self):
        """canonical_name là UNIQUE: trùng tên hiển thị thì cập nhật dòng cũ, không ném lỗi UNIQUE."""
        self.assertTrue(memory_engine.upsert_member_profile("Trùng Tên", "111", ""))
        self.assertTrue(memory_engine.upsert_member_profile("Trùng Tên", "222", ""))
        with sqlite3.connect(db_core.DB_PATH) as conn:
            rows = conn.execute("SELECT canonical_name, discord_id FROM member_profiles").fetchall()
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0], ("trùng tên", "222"))

    def test_gossip_chat_chung_includes_ingame_and_sect(self):
        memory_engine.upsert_member_profile("Lan", "9876543210", "Tố Vấn | Thành viên", sect="Tố Vấn")
        memory_engine.upsert_member_ingame("9876543210", "Lan", "HoaVuong", "Tố Vấn | Thành viên")
        memory_engine.record_gossip_message(
            "Lan",
            "Tố Vấn | Thành viên",
            "Ai đi hoạt động tối nay không?",
            "HoaVuong",
            "Chat chung",
            "Tố Vấn",
        )
        ctx = memory_engine.get_recent_gossip_context(5)
        self.assertIn("[Chat chung]", ctx)
        self.assertIn("Ingame: HoaVuong", ctx)
        self.assertIn("Phái: Tố Vấn", ctx)

    def test_reaction_and_gossip_channel_locks_in_source(self):
        bot_src = (ROOT / "core/bot.py").read_text(encoding="utf-8") + "\n" + (ROOT / "core/bot_message_service.py").read_text(encoding="utf-8")
        ch_src = (ROOT / "services/channel_handlers.py").read_text(encoding="utf-8")
        sch_src = (ROOT / "services/schedulers.py").read_text(encoding="utf-8")

        self.assertIn("allowed_react_ids = {cid for cid in (AI_TEAM_CHANNEL_ID, MEDIA_CONTRIB_CHANNEL_ID, REGISTER_CHANNEL_ID) if cid}", bot_src)
        self.assertNotIn("add_reaction(\"⚔️\")", ch_src)
        self.assertNotIn("add_reaction(\"📌\")", ch_src)
        self.assertNotIn("record_gossip_message(", ch_src)
        self.assertIn("if (WATCH_CHANNEL_ID and random.random() < 0.70)", sch_src)

    def test_gossip_channel_name_numeric_guard(self):
        cfg_src = (ROOT / "shared/config.py").read_text(encoding="utf-8")
        self.assertIn("if GOSSIP_CHANNEL_NAME.isdigit():", cfg_src)


if __name__ == "__main__":
    unittest.main()


class TestSelectiveSilentLearningAndAudit(unittest.TestCase):
    def test_chat_chung_selective_learning_before_return(self):
        """Chat chung: ghi hóng chuyện + học có chọn lọc TRƯỚC khi dừng pipeline.

        Sau Giai đoạn 2 logic được gom vào `_record_main_chat_activity`, nên test
        kiểm tra cả điểm gọi (trước `return`) lẫn thân helper.
        """
        with open("core/bot_message_service.py", encoding="utf-8") as f:
            src = f.read()
        idx_main = src.index("    if is_main_chat:\n        # Học có chọn lọc")
        block = src[idx_main:src.index("return", idx_main) + 6]
        self.assertIn("_record_main_chat_activity(ctx, learn_source_text)", block)
        self.assertLess(
            block.index("_record_main_chat_activity"),
            block.index("return"),
        )

        helper_start = src.index("async def _record_main_chat_activity(")
        helper = src[helper_start:src.index("async def _collect_knowledge_context", helper_start)]
        self.assertIn("should_attempt_learning", helper)
        self.assertIn("learn_from_message_bg", helper)
        self.assertLess(
            helper.index("should_attempt_learning"),
            helper.index("learn_from_message_bg"),
        )
        self.assertIn('"Chat chung"', helper)

    def test_startup_sqlite_has_timeout(self):
        with open("core/bot.py", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("sqlite3.connect(DB_PATH, timeout=15.0)", src)

    def test_loop_safe_lock_across_event_loops(self):
        import asyncio
        import services.web_research as web_research

        async def _use_lock():
            async with web_research.state_lock:
                await asyncio.sleep(0)
            return True

        self.assertTrue(asyncio.run(_use_lock()))
        self.assertTrue(asyncio.run(_use_lock()))
