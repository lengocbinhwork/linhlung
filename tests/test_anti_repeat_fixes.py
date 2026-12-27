"""Hồi quy V8: chặn lỗi lặp "khu vực", lặp mở đầu, lặp câu và nối kho tra cứu auto-chat."""
from __future__ import annotations

import unittest

from core import ai_engine
from services import schedulers
from services.utils import dedupe_repeated_phrase, strip_repetitive_openers


class TestCoordinateAndPhraseCleanup(unittest.TestCase):
    def test_sanitize_khong_sinh_khu_vuc_lap(self):
        out = ai_engine.sanitize_hallucinated_coordinates(
            "Mị Tỷ ở khu vực (123, 456) nhé",
            knowledge_context="",
        )
        self.assertNotIn("khu vực khu vực", out)
        self.assertNotIn("khu vực lân cận của khu vực lân cận", out)

    def test_sanitize_giu_toa_do_co_that(self):
        out = ai_engine.sanitize_hallucinated_coordinates(
            "Mốc cần tới là (905, 593) nhé",
            knowledge_context="Bản đồ Biện Kinh có mốc (905, 593)",
        )
        self.assertIn("(905, 593)", out)

    def test_dedupe_repeated_phrase(self):
        self.assertEqual(dedupe_repeated_phrase("khu vực khu vực lân cận"), "khu vực lân cận")
        self.assertEqual(
            dedupe_repeated_phrase("khu vực lân cận của khu vực lân cận"),
            "khu vực lân cận",
        )


class TestOpenerAndSimilarity(unittest.TestCase):
    def test_strip_opener_khong_khop_chuoi_con(self):
        text = "Hừ, chuyện nhỏ thôi."
        out = strip_repetitive_openers(text, "Bạn ấy hững hờ quá.")
        self.assertEqual(out, text)

    def test_is_too_similar_to_recent(self):
        recent = ["Jessica rất vui vì hôm nay trời đẹp và cả đội đang rảnh"]
        self.assertTrue(
            ai_engine.is_too_similar_to_recent(
                "Jessica rất vui vì hôm nay trời đẹp và cả đội đang rảnh",
                recent,
            )
        )
        self.assertFalse(
            ai_engine.is_too_similar_to_recent(
                "Mị Tỷ nhắc mọi người nhớ uống nước trước giờ bang chiến",
                recent,
            )
        )

    def test_anti_repeat_block_cho_tung_nhan_vat(self):
        repeated = ai_engine._build_anti_repeat_block(
            "char_1", ["perfect style", "perfect idea"]
        )
        self.assertIn("[TRÁNH LẶP Ở LƯỢT NÀY]:", repeated)
        self.assertIn("perfect", repeated)
        self.assertIn("muội", repeated)
        self.assertIn("Jessica", repeated)

        gentle = ai_engine._build_anti_repeat_block("char_2", [])
        self.assertIn("tiếng Anh", gentle)
        self.assertIn("dịu dàng", gentle)


class TestCoherenceInjection(unittest.TestCase):
    def test_inject_coherence_prompt_khong_lap_note(self):
        once = ai_engine._inject_coherence_prompt("Nội dung thử")
        twice = ai_engine._inject_coherence_prompt(once)
        self.assertEqual(twice.count("Bộ lọc tự kiểm tra trước khi xuất lời thoại:"), 1)
        self.assertEqual(once, twice)


class TestAutochatLookup(unittest.TestCase):
    def setUp(self):
        schedulers._RECENT_AUTOCHAT_LOOKUPS.clear()
        self.addCleanup(schedulers._RECENT_AUTOCHAT_LOOKUPS.clear)

    def test_pick_random_lookup_snippet_that_va_khong_lap_lien_tiep(self):
        label1, snippet1 = schedulers._pick_random_lookup_snippet(max_lines=6)
        label2, snippet2 = schedulers._pick_random_lookup_snippet(max_lines=6)
        self.assertTrue(snippet1.strip())
        self.assertTrue(snippet2.strip())
        self.assertTrue(label1.strip())
        self.assertTrue(label2.strip())
        self.assertNotEqual(label1, label2)


if __name__ == "__main__":
    unittest.main()
