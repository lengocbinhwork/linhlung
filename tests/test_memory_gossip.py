"""Test core/memory_gossip_service.py: gossip buffer, suy nghĩ nhân vật, dọn tri thức cũ."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import core.config as config
import services.db_core as db_core
import core.memory_gossip_service as mg


class TestGossipBuffer(unittest.TestCase):
    def setUp(self):
        mg._GOSSIP_BUFFER.clear()

    def test_ghi_va_lay_mot_lan(self):
        mg.record_gossip_message("Lan", "Trưởng lão", "Tối nay trăng đẹp", ingame_name="LanNhi", sect="Thanh Vân")
        first = mg.pop_unshared_gossip(limit=2)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["speaker"], "Lan")
        self.assertEqual(first[0]["text"], "Tối nay trăng đẹp")
        self.assertEqual(mg.pop_unshared_gossip(limit=2), [])

    def test_bo_qua_tin_rong_va_gioi_han_do_dai(self):
        mg.record_gossip_message("A", "", "   ")
        self.assertEqual(mg.pop_unshared_gossip(), [])
        mg.record_gossip_message("B", "", "x" * 500)
        item = mg.pop_unshared_gossip()[0]
        self.assertEqual(len(item["text"]), 280)

    def test_loc_tin_qua_cu(self):
        mg.record_gossip_message("C", "", "tin cũ")
        with patch.object(mg._time, "time", return_value=time.time() + 10_000):
            self.assertEqual(mg.pop_unshared_gossip(max_age_sec=10), [])

    def test_context_rong_va_co_noi_dung(self):
        self.assertEqual(mg.get_recent_gossip_context(), "")
        mg.record_gossip_message("D", "Đệ tử", "Sắp đột phá")
        ctx = mg.get_recent_gossip_context()
        self.assertIn("D", ctx)
        self.assertIn("Sắp đột phá", ctx)


class TestCharacterThoughts(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "gossip.db")
        self._p1 = patch.object(config, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p1.start()
        self._p2.start()
        db_core.init_db()

    def tearDown(self):
        self._p1.stop()
        self._p2.stop()
        self.tmpdir.cleanup()

    def _clock(self, start=None, step_sec=61.0):
        """Đồng hồ giả: mỗi lần gọi tăng ``step_sec`` giây (mặc định vượt ngưỡng cooldown 60s)."""
        base_dt = start or datetime(2026, 12, 29, 12, 0, 0, tzinfo=mg._VN_TZ)
        state = {"n": 0}

        def _now():
            dt = base_dt + timedelta(seconds=step_sec * state["n"])
            state["n"] += 1
            return dt

        return _now

    def test_append_va_format(self):
        self.assertTrue(mg.append_character_thought("linh", "Hôm nay ta thấy lạ", mood="vui"))
        txt = mg.format_character_thoughts("linh")
        self.assertIn("Hôm nay ta thấy lạ", txt)
        self.assertIn("vui", txt)

    def test_tu_choi_du_lieu_rong(self):
        self.assertFalse(mg.append_character_thought("", "abc"))
        self.assertFalse(mg.append_character_thought("linh", "   "))
        self.assertEqual(mg.format_character_thoughts(""), "")

    def test_giu_toi_da_max_keep(self):
        with patch.object(mg, "vn_now", side_effect=self._clock()):
            for i in range(5):
                self.assertTrue(mg.append_character_thought("ayin", f"suy nghĩ {i}", max_keep=2))
        txt = mg.format_character_thoughts("ayin", limit=10)
        self.assertIn("suy nghĩ 4", txt)
        self.assertIn("suy nghĩ 3", txt)
        self.assertNotIn("suy nghĩ 0", txt)

    def test_khong_luu_lap_suy_nghi_lien_tiep(self):
        # Cùng char_key + cùng nội dung (sau chuẩn hóa khoảng trắng/hoa thường) -> bỏ qua.
        with patch.object(mg, "vn_now", side_effect=self._clock()):
            self.assertTrue(mg.append_character_thought("linh", "Ta đang nghĩ về Biện Kinh"))
            self.assertFalse(mg.append_character_thought("linh", "Ta đang nghĩ về Biện Kinh"))
            self.assertFalse(mg.append_character_thought("linh", "  ta đang nghĩ   về biện kinh  ", mood="buồn"))
            with db_core._connect() as conn:
                n = conn.execute("SELECT COUNT(*) FROM character_thoughts WHERE char_key = 'linh'").fetchone()[0]
            self.assertEqual(n, 1)

            # Sửa DB-4: chống lặp trên TOÀN BỘ bản ghi còn giữ (không chỉ bản mới nhất):
            # A -> B -> A vẫn bị chặn vì A cũ còn trong cửa sổ lưu.
            self.assertTrue(mg.append_character_thought("linh", "Suy nghĩ khác"))
            self.assertFalse(mg.append_character_thought("linh", "Ta đang nghĩ về Biện Kinh"))

            # Nhân vật khác trùng nội dung vẫn ghi bình thường (khóa là char_key).
            # "ayin" giữ lại như khóa lịch sử DB cũ; "mị tỷ" là khóa mới của char_2.
            self.assertTrue(mg.append_character_thought("ayin", "Ta đang nghĩ về Biện Kinh"))
            self.assertTrue(mg.append_character_thought("mị tỷ", "Ta đang nghĩ về Biện Kinh"))
            self.assertIn("Ta đang nghĩ về Biện Kinh", mg.format_character_thoughts("mị tỷ", limit=10))
            self.assertEqual(mg.format_character_thoughts("linh", limit=10).count("Ta đang nghĩ về Biện Kinh"), 1)

    def test_chan_ghi_duoi_60_giay_moi_nhan_vat(self):
        base_dt = datetime(2026, 12, 29, 12, 0, 10, tzinfo=mg._VN_TZ)
        with patch.object(mg, "vn_now", return_value=base_dt):
            self.assertTrue(mg.append_character_thought("linh", "Suy nghĩ đầu tiên"))
            # Cùng phút (< 60 giây) với nội dung khác -> bị chặn.
            self.assertFalse(mg.append_character_thought("linh", "Suy nghĩ thứ hai"))
        with patch.object(mg, "vn_now", return_value=base_dt + timedelta(seconds=30)):
            self.assertFalse(mg.append_character_thought("linh", "Suy nghĩ thứ hai"))
        with patch.object(mg, "vn_now", return_value=base_dt + timedelta(seconds=60)):
            self.assertTrue(mg.append_character_thought("linh", "Suy nghĩ thứ hai"))
            self.assertTrue(mg.append_character_thought("char_2", "Nhân vật khác không bị vướng cooldown"))

    def test_cleanup_tri_thuc_cu(self):
        self.assertEqual(mg.cleanup_stale_unpinned_knowledge(days=21), 0)


if __name__ == "__main__":
    unittest.main()
