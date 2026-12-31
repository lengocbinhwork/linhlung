"""Hồi quy B4-14: dọn dead code thật sự, không làm mất tính năng/lệnh đang dùng."""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import unittest

from core import bot as bot_mod


class TestEconomyRegistryNoDrift(unittest.TestCase):
    """Bảng tên lệnh kinh tế phải tự đồng bộ với bảng dispatch thật."""

    def test_lenh_co_trong_dispatch_deu_duoc_nhan(self):
        from community.economy_cmd_service import _DISPATCH_TABLE

        self.assertGreater(len(_DISPATCH_TABLE), 20)
        missing = sorted(c for c in _DISPATCH_TABLE if not bot_mod._is_economy_cmd_text(c))
        self.assertEqual(missing, [], f"Bảng tên lệnh bị trôi: {missing}")

    def test_alias_cu_van_giu(self):
        for cmd in ("sbank", "sdeposit", "scap", "slevel", "Svi"):
            self.assertTrue(bot_mod._is_economy_cmd_text(cmd), cmd)

    def test_cau_chat_thuong_khong_bi_coi_la_lenh(self):
        self.assertFalse(bot_mod._is_economy_cmd_text("xin chào mọi người"))


class TestDeadCodeRemoved(unittest.TestCase):
    """Các symbol chết đã được xoá (không còn import/call ở đâu)."""

    def test_shim_khong_con_ack_chet(self):
        from shared.interaction_shim import EphemeralChannel

        self.assertFalse(hasattr(EphemeralChannel, "_ack"))
        self.assertFalse(hasattr(EphemeralChannel, "_ensure_ack"))

    def test_lookup_hub_khong_con_alias_chet(self):
        import core.lookup_hub_panel as lhp

        for name in ("LOOKUPHUB_ID_PREFIX", "MAIN_CATEGORY_KEYS", "CATEGORY_GRID_KEYS"):
            self.assertFalse(hasattr(lhp, name), f"còn dead code {name}")

    def test_tinh_nang_quan_trong_van_con(self):
        # Chống hồi quy: dọn dead code không được xoá tính năng đang dùng.
        import core.admin_panel as ap
        import core.game_hub_panel as ghp
        import core.lookup_hub_panel as lhp
        import community.game_ui as gu

        self.assertTrue(hasattr(ap, "AdminPanelView"))
        self.assertTrue(hasattr(ghp, "GameHubView"))
        self.assertTrue(hasattr(lhp, "LookupHubView"))
        self.assertTrue(hasattr(ghp, "ADMIN_COMMAND_PREFIXES"))
        self.assertTrue(hasattr(lhp, "ADMIN_COMMAND_PREFIXES"))
        self.assertTrue(hasattr(gu, "TaiXiuPanelView"))
        from shared.interaction_shim import PanelMessageShim

        self.assertTrue(hasattr(PanelMessageShim, "reply"))


if __name__ == "__main__":
    unittest.main()
