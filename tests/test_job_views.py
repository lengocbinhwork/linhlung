"""Test trực tiếp economy/job_views.py (builder tách khỏi job_ui để giảm phụ thuộc vòng)."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import unittest

import discord

import economy.job_ui as ju
import economy.job_views as jv


class TestJobViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.classes = jv.build_job_view_classes(ju)

    def test_tra_ve_du_cac_lop_ui(self):
        self.assertEqual(
            set(self.classes),
            {"JobHubView", "CompanyDetailView", "ContractSelectView", "EligibilityView", "ConfirmApplicationView"},
        )
        for name, obj in self.classes.items():
            self.assertIsInstance(obj, type, name)
            self.assertTrue(issubclass(obj, (discord.ui.View, discord.ui.Modal)), name)

    def test_hub_co_select_du_cong_ty(self):
        hub = self.classes["JobHubView"](author_id=123)
        self.assertEqual(hub.author_id, 123)
        self.assertGreater(len(hub.children), 0)
        self.assertLessEqual(hub.timeout or 0, 600)
        selects = [c for c in hub.children if isinstance(c, discord.ui.Select)]
        self.assertEqual(len(selects), 1)
        self.assertEqual(len(selects[0].options), len(ju.CORPORATIONS))

    def test_company_detail_va_contract_giu_tham_so(self):
        detail = self.classes["CompanyDetailView"](author_id=7, code="VAPH")
        self.assertEqual((detail.author_id, detail.code), (7, "VAPH"))
        contract = self.classes["ContractSelectView"](author_id=7, code="VAPH")
        self.assertEqual((contract.author_id, contract.code), (7, "VAPH"))
        self.assertGreater(len(contract.children), 0)

    def test_confirm_application_luu_hop_dong(self):
        view = self.classes["ConfirmApplicationView"](author_id=9, code="NOOD", days=30, penalty=150)
        self.assertEqual((view.author_id, view.code, view.days, view.penalty), (9, "NOOD", 30, 150))

    def test_builder_tra_rong_khi_thieu_discord(self):
        class _NoDiscord:
            discord = None

        self.assertEqual(jv.build_job_view_classes(_NoDiscord()), {})


if __name__ == "__main__":
    unittest.main()
