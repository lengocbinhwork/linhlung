from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import community.community_core as cc
import community.community_features as cf
import community.community_games as cg
import services.db_core as db_core


class TestCollectionsAndTrash(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db_path = db_core.DB_PATH
        db_core.DB_PATH = str(Path(self._tmp.name) / "test.db")
        db_core.init_db()

    def tearDown(self):
        db_core.DB_PATH = self._orig_db_path
        self._tmp.cleanup()

    def test_fishing_trash_gives_nothing(self):
        trash_fish = {"id": "rac_giay_cu", "name": "Giày Rách Dưới Đáy", "emoji": "🥿", "sell_price": 0, "rarity": "trash", "collectible": False}
        with mock.patch.object(cc, "_roll_loot", return_value=trash_fish):
            ok, msg = cf.do_fishing("111", "Tester")
        self.assertTrue(ok)
        self.assertNotIn("[", msg)
        self.assertNotIn("(", msg)
        self.assertEqual(cf.get_inventory("111"), {})
        self.assertEqual(cf.get_member_collections("111"), {})

    def test_fishing_rare_adds_to_inventory_and_collection(self):
        rare_fish = {"id": "ca_ngan_ha", "name": "Cá Ngân Hà", "emoji": "🐠", "sell_price": 240, "rarity": "epic", "collectible": True}
        with mock.patch.object(cc, "_roll_loot", return_value=rare_fish):
            ok, msg = cf.do_fishing("112", "Tester")
        self.assertTrue(ok)
        self.assertIn("MỚI!", msg)
        self.assertEqual(cf.get_inventory("112").get("ca_ngan_ha"), 1)
        cols = cf.get_member_collections("112", "fish")
        self.assertIn("ca_ngan_ha", cols)
        self.assertEqual(cols["ca_ngan_ha"]["found_count"], 1)

    def test_mining_trash_and_rare(self):
        trash_ore = {"id": "rac_dat_set", "name": "Cục Đất Vụn", "emoji": "🧱", "sell_price": 0, "rarity": "trash", "collectible": False}
        with mock.patch.object(cc, "_roll_loot", return_value=trash_ore):
            ok, msg = cf.do_mining("113", "Miner")
        self.assertTrue(ok)
        self.assertNotIn("[", msg)
        self.assertNotIn("(", msg)
        self.assertEqual(cf.get_inventory("113"), {})
        self.assertEqual(cf.get_member_collections("113"), {})

        rare_ore = {"id": "hong_ngoc", "name": "Hồng Ngọc Huyết Long", "emoji": "💎", "sell_price": 310, "rarity": "epic", "collectible": True}
        with mock.patch.object(cc, "_roll_loot", return_value=rare_ore):
            ok, msg = cf.do_mining("114", "Miner")
        self.assertTrue(ok)
        self.assertIn("MỚI!", msg)
        self.assertNotIn("sbosuutam", msg)
        self.assertNotIn("(", msg)
        self.assertEqual(cf.get_inventory("114").get("hong_ngoc"), 1)
        self.assertIn("hong_ngoc", cf.get_member_collections("114", "ores"))

    def test_logging_trash_and_bonus_forest_find(self):
        trash_wood = {"id": "rac_canh_kho", "name": "Cành Cây Khô Mục", "emoji": "🍂", "sell_price": 0, "rarity": "trash", "collectible": False}
        bird = {"id": "chim_sao_bac", "name": "Sáo Bạc Hót Hay", "emoji": "🦜", "sell_price": 95, "rarity": "rare", "kind_label": "Chim", "collectible": True}
        with mock.patch.object(cg, "_roll_loot", side_effect=[trash_wood, bird]), \
             mock.patch.object(cf.random, "random", return_value=0.01):
            ok, msg = cf.do_logging("115", "Woodcutter")
        self.assertTrue(ok)
        self.assertIn("chặt trúng", msg)
        self.assertNotIn("[", msg)
        self.assertNotIn("(", msg)
        self.assertIn("Sáo Bạc Hót Hay", msg)
        self.assertIn("🦜", msg)
        self.assertNotIn("rac_canh_kho", cf.get_inventory("115"))
        self.assertEqual(cf.get_inventory("115").get("chim_sao_bac"), 1)
        self.assertIn("chim_sao_bac", cf.get_member_collections("115", "forest"))

    def test_collection_persists_after_sell_and_embed_builds(self):
        cf.record_collection_item("116", "forest", "ong_chua")
        cf.add_inventory_item("116", "ong_chua", 1)
        cf.sell_item("116", "Keeper", "ong_chua", 1)
        self.assertEqual(cf.get_inventory("116").get("ong_chua", 0), 0)
        self.assertIn("ong_chua", cf.get_member_collections("116", "forest"))
        rendered = cf.build_collection_embed("116", "Keeper", "rung")
        if hasattr(rendered, "fields"):
            joined = " ".join(f.value for f in rendered.fields)
        else:
            joined = str(rendered)
        self.assertIn("Ong Chúa Hoàng Kim", joined)
        self.assertIn("🐝", joined)

    def test_all_trash_items_have_zero_sell_price(self):
        cfg = cf.get_shop_items_config()
        for sec in ("fish", "ores", "woods"):
            for it in cfg.get(sec) or []:
                if str(it.get("rarity", "")).lower() == "trash":
                    self.assertEqual(int(it.get("sell_price", -1)), 0, it["id"])



    def test_sell_item_rejects_trash(self):
        cf.add_inventory_item("117", "rac_giay_cu", 1)
        ok, msg = cf.sell_item("117", "Tester", "rac_giay_cu", 1)
        self.assertFalse(ok)
        self.assertIn("không thu mua", msg)

    def test_scuahang_excludes_trash_and_shows_forest_summary(self):
        src = Path("community/community_features.py").read_text(encoding="utf-8") + "\n" + Path("community/economy_cmd_service.py").read_text(encoding="utf-8")
        self.assertIn("không thu mua rác 0 Ngân phiếu", src)
        self.assertIn('str(x.get("rarity", "")).lower() != "trash"', src)


if __name__ == "__main__":
    unittest.main()
