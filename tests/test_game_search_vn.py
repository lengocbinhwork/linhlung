from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import unittest

import community.game_search as game_search


class TestGameSearchVietnameseEdgeCases(unittest.TestCase):
    def test_gs01_nhung_does_not_trigger_hung(self):
        kc, kl = game_search.search_ky_ngo_context("nhân gian hàng châu có những gì")
        nc, nl = game_search.search_nhan_gian_context("nhân gian hàng châu có những gì")
        self.assertEqual(kc, "")
        self.assertFalse(kl)
        self.assertIn("DỮ LIỆU NHÂN GIAN HÀNG CHÂU", nc)
        self.assertTrue(nl)

    def test_gs01_hung_accented_does_not_trigger_hung_tier(self):
        kc, kl = game_search.search_ky_ngo_context("hùng biện kinh")
        self.assertNotIn("— HUNG", kc)
        self.assertFalse(kl)

    def test_gs01_hung_tier_still_works_when_explicit(self):
        kc, kl = game_search.search_ky_ngo_context("kỳ ngộ hung biện kinh")
        self.assertIn("BIỆN KINH — HUNG", kc)
        self.assertTrue(kl)

    def test_gs02_unindexed_map_nhan_gian_yields_to_web(self):
        kc, _ = game_search.search_ky_ngo_context("kỳ ngộ đông cực hải")
        nc, _ = game_search.search_nhan_gian_context("nhân gian đông cực hải")
        self.assertEqual(kc, "")
        self.assertEqual(nc, "")

    def test_gs02_nhan_gian_blocks_other_categories(self):
        for q in ("hồng trần biện kinh", "nội công hàng châu", "tuyệt kỹ từ châu"):
            nc, _ = game_search.search_nhan_gian_context(q)
            self.assertEqual(nc, "", msg=f"Should yield for: {q}")

    def test_gs03_dao_khe_thon_co_ky_ngo_gi_returns_full_list(self):
        kc, kl = game_search.search_ky_ngo_context("đào khê thôn có kỳ ngộ gì")
        self.assertIn("ĐÀO KHÊ THÔN (14 mục)", kc)
        self.assertTrue(kl)

    def test_gs04_overview_co_may_ky_ngo(self):
        kc, kl = game_search.search_ky_ngo_context("có mấy kỳ ngộ")
        self.assertIn("TỔNG QUAN KHO KỲ NGỘ", kc)
        self.assertFalse(kl)

    def test_gs04_overview_nhan_gian(self):
        nc, nl = game_search.search_nhan_gian_context("tổng hợp nhân gian")
        self.assertIn("TỔNG QUAN KHO NHÂN GIAN", nc)
        self.assertFalse(nl)

    def test_gs05_fuzzy_exact_match_no_false_positive(self):
        self.assertFalse(game_search.has_exact_quest_match("tieu cat o dau"))
        self.assertFalse(game_search.has_exact_quest_match("tập trung câu cá"))

    def test_positive_tier_and_both_categories(self):
        kc, kl = game_search.search_ky_ngo_context("dai cat bien kinh")
        self.assertIn("BIỆN KINH — ĐẠI CÁT", kc)
        self.assertTrue(kl)
        kc2, _ = game_search.search_ky_ngo_context("kỳ ngộ và nhân gian biện kinh")
        nc2, _ = game_search.search_nhan_gian_context("kỳ ngộ và nhân gian biện kinh")
        self.assertIn("BIỆN KINH", kc2)
        self.assertIn("BIỆN KINH", nc2)

    def test_positive_exact_quest_name(self):
        self.assertTrue(game_search.has_exact_quest_match("Sen Thanh Thoảng Hương"))
        nc, _ = game_search.search_nhan_gian_context("Sen Thanh Thoảng Hương")
        self.assertIn("Sen Thanh Thoảng Hương", nc)


if __name__ == "__main__":
    unittest.main()
