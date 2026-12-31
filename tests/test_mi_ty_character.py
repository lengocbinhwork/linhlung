"""Hồi quy V8: char_2 đổi từ AYin sang Mị Tỷ (Hóa Cốt Mị — môn phái Tố Vấn).

Kiểm tra đồng bộ: characters.json, pattern nhận diện, prompt hệ thống, bộ lọc
hậu xử lý, bộ lọc memory và các biến môi trường/webhook cũ còn nguyên.
"""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _chars_payload() -> dict:
    return json.loads((ROOT / "data" / "characters.json").read_text(encoding="utf-8"))


class TestNhanVatMiTy(unittest.TestCase):
    def test_ten_nhan_vat_char_1_va_char_2(self):
        chars = _chars_payload()["characters"]
        self.assertEqual(set(chars), {"char_1", "char_2"})
        self.assertEqual(chars["char_1"]["name"], "Jessica")
        self.assertEqual(chars["char_2"]["name"], "Mị Tỷ")
        self.assertEqual(chars["char_2"]["gender"], "female")

    def test_resolved_config_tra_ve_ten_moi(self):
        from shared.config import get_characters_config

        chars = get_characters_config()["characters"]
        self.assertEqual(chars["char_1"]["name"], "Jessica")
        self.assertEqual(chars["char_2"]["name"], "Mị Tỷ")
        # Pattern mặc định trong config phải khớp characters.json
        self.assertEqual(chars["char_2"]["patterns"], _chars_payload()["characters"]["char_2"]["patterns"])

    def test_pattern_khop_mi_ty(self):
        patterns = _chars_payload()["characters"]["char_2"]["patterns"]
        for text in ("Mị Tỷ ơi", "mi ty oi", "Mi Ty", "Hóa Cốt Mị", "hoa cot mi", "char_2"):
            self.assertTrue(
                any(re.search(p, text, flags=re.IGNORECASE | re.UNICODE) for p in patterns),
                msg=f"pattern không khớp: {text}",
            )
        self.assertFalse(
            any(re.search(p, "Jessica ơi", flags=re.IGNORECASE | re.UNICODE) for p in patterns),
            msg="pattern char_2 không được khớp tên Jessica",
        )

    def test_resolve_called_characters_mi_ty(self):
        from services.utils import resolve_called_characters

        for text in ("Mị Tỷ ơi", "mi ty oi", "Hóa Cốt Mị đây", "hoa cot mi"):
            self.assertIn("char_2", resolve_called_characters(text), msg=text)
        self.assertNotIn("char_2", resolve_called_characters("Jessica ơi"))

    def test_prompt_giu_du_quy_tac_ky_thuat(self):
        chars = _chars_payload()["characters"]
        for key, must_have in (
            ("char_1", ("Mị Tỷ", "Cửu Linh", "từ tiếng Anh", "NGOẠI LỆ TÔN KÍNH")),
            ("char_2", ("Hóa Cốt Mị", "Tố Vấn", "trị liệu", "Jessica", "NGOẠI LỆ TÔN KÍNH")),
        ):
            prompt = chars[key]["prompt"]
            self.assertIn("1-2 câu", prompt)
            self.assertIn("emoji", prompt)
            self.assertIn("(x, y)", prompt)
            self.assertIn("nữ", prompt)
            for piece in must_have:
                self.assertIn(piece, prompt, msg=f"{key} thiếu {piece}")
            for bad in ("AYin", "thanh kiếm không có mắt", "tỷ cứ khéo lo", "muội muội"):
                self.assertNotIn(bad, prompt, msg=f"{key} còn sót {bad}")

    def test_tham_so_goi_y(self):
        chars = _chars_payload()["characters"]
        self.assertTrue(chars["char_1"]["independent_thinking"])
        self.assertEqual(chars["char_1"]["thinking_budget"], 0)
        self.assertEqual(chars["char_1"]["guide_thinking_budget"], 512)
        self.assertEqual(chars["char_1"]["temperature"], 0.8)
        self.assertEqual(chars["char_1"]["guide_temperature"], 0.65)
        self.assertTrue(chars["char_2"]["independent_thinking"])
        self.assertEqual(chars["char_2"]["thinking_budget"], 0)
        self.assertEqual(chars["char_2"]["guide_thinking_budget"], 1024)
        self.assertEqual(chars["char_2"]["temperature"], 0.68)
        self.assertEqual(chars["char_2"]["guide_temperature"], 0.55)


class TestPromptHeThongVaHauXuLy(unittest.TestCase):
    def test_coherence_note_khong_con_luat_ayin(self):
        from core import ai_engine

        note = ai_engine._COHERENCE_NOTE
        low = note.lower()
        for bad in ("ayin", "thanh kiếm không có mắt", "ayin là tỷ tỷ"):
            self.assertNotIn(bad, low)
        self.assertIn("mị tỷ", low)
        self.assertIn("cửu linh", low)
        self.assertIn("tố vấn", low)
        self.assertIn("2-3 lượt trước", low)

    def test_guide_coherence_note_xung_ho_nu_tinh(self):
        from core import ai_engine

        self.assertIn(
            "Giữ đúng xưng hô nữ tính và giọng điệu từng nhân vật ở câu dẫn ngắn, không dùng *...* hay [...].",
            ai_engine._GUIDE_COHERENCE_NOTE,
        )

    def test_clean_style_giu_alias_va_khong_cat_nham(self):
        from services.utils import clean_ayin_style, clean_character_style

        self.assertIs(clean_ayin_style, clean_character_style)
        # Lịch sử chưa lặp đuôi gọi tên -> giữ nguyên câu tự nhiên của Mị Tỷ.
        self.assertEqual(
            clean_character_style("Tỷ theo liền đây, Jessica.", recent_history_text="Jessica."),
            "Tỷ theo liền đây, Jessica.",
        )
        self.assertEqual(clean_character_style("Mọi người nhớ luyện công nhé."), "Mọi người nhớ luyện công nhé.")

    def test_bo_loc_tu_dem_bo_cum_cu(self):
        from services.utils import _REPETITIVE_OPENER_RE

        self.assertIsNone(_REPETITIVE_OPENER_RE.match("Tỷ cứ khéo lo, chuyện nhỏ."))
        self.assertIsNotNone(_REPETITIVE_OPENER_RE.match("Hì hì, chuyện nhỏ."))
        self.assertIsNotNone(_REPETITIVE_OPENER_RE.match("Ừm, tỷ nghe rồi."))


class TestBoLocMemory(unittest.TestCase):
    def test_chan_ghi_mi_ty_thanh_member(self):
        from core.memory_engine import upsert_member_profile

        for name in ("Mị Tỷ", "MI TY", "Hóa Cốt Mị", "HOA COT MI", "Mị Tỷ (Hóa Cốt Mị)", "Jessica", "AYin"):
            self.assertFalse(upsert_member_profile(name), msg=f"phải chặn ghi member: {name}")


class TestBienMoiTruongWebhook(unittest.TestCase):
    def test_env_va_webhook_cu_con_nguyen(self):
        env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
        for key in (
            "JESSICA_BOT_TOKEN",
            "AYIN_BOT_TOKEN",
            "LINHLUNG_BOT_TOKEN",
            "JESSICA_WEBHOOK_URL",
            "AYIN_WEBHOOK_URL",
            "WEBHOOK_1_URL",
            "WEBHOOK_2_URL",
        ):
            self.assertIn(f"{key}=", env_example, msg=f"thiếu {key} trong .env.example")

        chars = _chars_payload()["characters"]
        self.assertEqual(chars["char_1"]["webhook_env_keys"], ["JESSICA_WEBHOOK_URL", "WEBHOOK_1_URL"])
        self.assertEqual(chars["char_2"]["webhook_env_keys"], ["AYIN_WEBHOOK_URL", "WEBHOOK_2_URL"])

        import shared.config as shared_config

        self.assertTrue(hasattr(shared_config, "AYIN_BOT_TOKEN"))
        self.assertTrue(hasattr(shared_config, "JESSICA_BOT_TOKEN"))
        shared_src = (ROOT / "shared" / "config.py").read_text(encoding="utf-8")
        self.assertIn("AYIN_WEBHOOK_URL", shared_src)
        self.assertIn("WEBHOOK_2_URL", shared_src)
        core_src = (ROOT / "core" / "config.py").read_text(encoding="utf-8")
        self.assertIn("AYIN_BOT_TOKEN", core_src)


class TestSuKienVaDuLieuGiuNguyen(unittest.TestCase):
    def test_van_chuyen_bang_goi_mi_ty(self):
        data = json.loads((ROOT / "data" / "events_data.json").read_text(encoding="utf-8"))
        ev = next(e for e in data["GUILD_REMINDER_EVENTS"] if e["id"] == "van_chuyen_bang_daily")
        self.assertEqual(ev["at"], "05:00")
        self.assertEqual(ev["messages"][0][0], "char_1")
        self.assertIn("Mị Tỷ ơi", ev["messages"][0][1])
        self.assertNotIn("AYin", ev["messages"][0][1])
        self.assertEqual(ev["messages"][1][0], "char_2")
        self.assertIn("Jessica", ev["messages"][1][1])

    def test_giai_dau_bang_hoi_giu_channel_id(self):
        data = json.loads((ROOT / "data" / "events_data.json").read_text(encoding="utf-8"))
        ev = next(e for e in data["GUILD_REMINDER_EVENTS"] if e["id"] == "giai_dau_bang_hoi_sat")
        self.assertEqual(ev["channel_id"], 1576380046506205194)
        self.assertEqual(ev["at"], "19:50")

    def test_du_lieu_hoc_va_thu_muc_giu_nguyen(self):
        self.assertTrue((ROOT / "data" / "learned_knowledge_snapshot.json").is_file())
        self.assertTrue((ROOT / "data" / "ky_ngo").is_dir())
        self.assertTrue((ROOT / "data" / "nhan_gian").is_dir())


if __name__ == "__main__":
    unittest.main()
