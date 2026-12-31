from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import asyncio
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

_TMP_DIR = tempfile.TemporaryDirectory()
_TMP_DB = os.path.join(_TMP_DIR.name, "test_game_rebuild.db")
os.environ["DB_PATH"] = _TMP_DB

import core.config as config
config.DB_PATH = _TMP_DB

import services.db_core as db_core
db_core.DB_PATH = _TMP_DB
db_core.init_db()

import community.community_features as cf
import community.game_ui as game_ui


class TestGameRebuild(unittest.TestCase):
    def test_schema_version_8(self):
        st = db_core.get_pragma_status()
        self.assertEqual(int(st["user_version"]), 16)

    def test_taixiu_payout_multipliers(self):
        self.assertEqual(cf.calc_taixiu_payout("tai", 100, 11), 200)
        self.assertEqual(cf.calc_taixiu_payout("tai", 100, 10), 0)
        self.assertEqual(cf.calc_taixiu_payout("xiu", 100, 10), 200)
        self.assertEqual(cf.calc_taixiu_payout("xiu", 100, 11), 0)
        self.assertEqual(cf.calc_taixiu_payout("chan", 100, 12), 200)
        self.assertEqual(cf.calc_taixiu_payout("chan", 100, 13), 0)
        self.assertEqual(cf.calc_taixiu_payout("le", 100, 13), 200)
        self.assertEqual(cf.calc_taixiu_payout("le", 100, 12), 0)
        self.assertEqual(cf.calc_taixiu_payout("3", 10, 3), 1500)
        self.assertEqual(cf.calc_taixiu_payout("18", 10, 18), 1500)
        self.assertEqual(cf.calc_taixiu_payout("4", 10, 4), 500)
        self.assertEqual(cf.calc_taixiu_payout("17", 10, 17), 500)
        self.assertEqual(cf.calc_taixiu_payout("10", 10, 10), 60)
        self.assertEqual(cf.calc_taixiu_payout("11", 10, 11), 60)
        self.assertEqual(cf.calc_taixiu_payout("11", 10, 12), 0)

    def test_parse_bet_token(self):
        self.assertEqual(cf._parse_bet_token("10k"), 10_000)
        self.assertEqual(cf._parse_bet_token("500"), 500)
        self.assertEqual(cf._parse_bet_token("1m"), 1_000_000)
        self.assertEqual(cf._parse_bet_token("1,000"), 1_000)
        self.assertIsNone(cf._parse_bet_token("abc"))
        self.assertIsNone(cf._parse_bet_token("0"))

    def test_game_prefs_persistence(self):
        uid = "800001"
        p0 = cf.get_game_prefs(uid)
        self.assertTrue(p0["all_games_enabled"])
        p1 = cf.save_game_prefs(uid, quick_bet_amount=250, presets=[50, 100, 250, 500, 1000], taixiu_enabled=False)
        self.assertEqual(p1["quick_bet_amount"], 250)
        self.assertFalse(p1["taixiu_enabled"])
        p2 = cf.get_game_prefs(uid)
        self.assertEqual(p2["quick_bet_amount"], 250)
        self.assertFalse(p2["taixiu_enabled"])

    def test_hunting_requires_weapon_then_succeeds(self):
        uid = "800002"
        cf.add_coins(uid, 500, "Hunter")
        ok1, msg1 = cf.do_hunting(uid, "Hunter")
        self.assertFalse(ok1)
        self.assertIn("kiem_go", msg1)
        ok_buy, _ = cf.buy_item(uid, "Hunter", "kiem_go", 1)
        self.assertTrue(ok_buy)
        ok2, msg2 = cf.do_hunting(uid, "Hunter")
        self.assertTrue(ok2)
        self.assertIn("săn được", msg2)
        ok3, msg3 = cf.do_hunting(uid, "Hunter")
        self.assertFalse(ok3)
        self.assertIn("chờ", msg3)

    def test_logging_and_smelting(self):
        uid = "800003"
        ok_chop, msg_chop = cf.do_logging(uid, "Logger")
        self.assertTrue(ok_chop)
        self.assertTrue(("đốn được" in msg_chop) or ("chặt trúng" in msg_chop), msg_chop)

        ok_smelt_fail, _ = cf.do_smelting(uid, "Smelter", "sat")
        self.assertFalse(ok_smelt_fail)
        cf.add_inventory_item(uid, "quang_sat", 2)
        ok_smelt, msg_smelt = cf.do_smelting(uid, "Smelter", "sat")
        self.assertTrue(ok_smelt)
        self.assertIn("Thỏi Sắt", msg_smelt)
        self.assertNotIn("(", msg_smelt)
        self.assertNotIn("[", msg_smelt)
        self.assertEqual(cf.get_inventory(uid).get("thoi_sat", 0), 1)

    def test_daily_quests_and_claim_once(self):
        uid = "800004"
        cf._mark_daily_quest(uid, "fish_done")
        cf._mark_daily_quest(uid, "mine_done")
        ok_early, _ = cf.claim_daily_quest_reward(uid, "Quester")
        self.assertFalse(ok_early)
        cf._mark_daily_quest(uid, "chop_done")
        ok1, msg1 = cf.claim_daily_quest_reward(uid, "Quester")
        self.assertTrue(ok1)
        self.assertIn("+150", msg1)
        ok2, _ = cf.claim_daily_quest_reward(uid, "Quester")
        self.assertFalse(ok2)

    def test_tx_history_rounds_profile_and_leaderboards(self):
        uid = "800005"
        cf.get_or_create_wallet(uid, "VIP")
        cf.record_tx(uid, "daily", 70, 170, "Test daily")
        txs = cf.get_tx_history(uid, 5)
        self.assertGreaterEqual(len(txs), 1)
        self.assertEqual(txs[0]["tx_type"], "daily")

        cf.save_game_round("7az6se", 123, [3, 4, 5], 12, "Tài • Chẵn", {uid: {"name": "VIP", "pick": "tai", "amount": 50}})
        rd = cf.get_round_info("7az6se")
        self.assertIsNotNone(rd)
        self.assertEqual(rd["total"], 12)

        ok_bio, _ = cf.set_user_bio(uid, "VIP", "Đệ tử thích câu cá")
        self.assertTrue(ok_bio)
        card = cf.get_profile_card_text(uid, "VIP")
        self.assertIn("Đệ tử thích câu cá", card)
        place = cf.get_user_rank_place(uid, "VIP")
        self.assertIn("Phú hộ", place)

        for btype in ("xu", "fish", "hunt", "chop", "streak", "ticket"):
            title, _rows = cf.get_leaderboard_by_type(btype, 5)
            self.assertTrue(title.startswith(("🏆", "🔥", "🎣", "🏹", "🪓", "🎫", "<:", "<a:")))

    def test_help_categories_and_no_underscore_commands(self):
        self.assertEqual(len(game_ui.HELP_CATEGORIES), 6)
        admin_cmds = {
            "ssynclog", "ssynccode", "ssyncknowledge", "ssyncevents", "smediastats",
            "sgossip", "shealth", "susage", "ssetuptable", "sbxhchat", "stopchat",
            "schannels", "sghim", "ssetrate", "sforget",
            "svaitro", "shoso", "skienthuc", "ssyncbaodanh", "scongxu", "struxu", "sadminxu",
        }
        new_econ_cmds = {
            "strogiup", "strogiúp", "shelp", "smenu", "skinhte", "sgame", "s",
            "stanthu", "sstart", "sgs", "sdiemdanh", "sdaily", "svi", "sxu", "sbalance", "sbal", "sstreak", "sticket",
            "sls", "slichsu", "snv", "squest", "sanxin", "stangxu", "sgive",
            "scauca", "sfishing", "sfish", "sdaomo", "smine", "smining",
            "ssanthu", "schatcay", "sluyenkim", "scd", "stkcauca",
            "sbanca", "sbanmo", "sbanthu", "sbango", "sore", "smo", "squang",
            "sthu", "sgo", "svukhi", "sriu", "spet", "sitem",
            "scuahang", "sshop", "sshopban", "smua", "sbuy", "sban", "ssell",
            "stui", "skho", "sinv", "stungxu", "staixiu", "sid",
            "smotk", "smotaikhoan", "snganhang", "sbank", "snh",
            "sgui", "sguitien", "sdeposit", "srut", "sruttien", "swithdraw",
            "svay", "svaytien", "sborrow", "strano", "stra", "srepay",
            "sbxh", "sbxhxu", "stopxu", "sbxhfish", "sbxhstreak", "sbxhsanthu", "sbxhcc", "sbxhticket",
            "splace", "spc", "sstats", "stk", "sbio", "scap", "slevel", "srank",
        }
        self.assertEqual(admin_cmds & new_econ_cmds, set())
        for c in new_econ_cmds:
            self.assertNotIn("_", c, f"Economy command must not contain underscore: {c}")


    def test_concurrent_fishing_cooldown_atomic(self):
        from concurrent.futures import ThreadPoolExecutor
        uid = "800010"
        with ThreadPoolExecutor(max_workers=10) as ex:
            results = list(ex.map(lambda _: cf.do_fishing(uid, "Fisher")[0], range(10)))
        self.assertEqual(results.count(True), 1)
        self.assertGreater(cf._get_cooldown_remaining_db(uid, "fish"), 0.0)

    def test_concurrent_hunting_cooldown_atomic(self):
        from concurrent.futures import ThreadPoolExecutor
        uid = "800011"
        cf.add_coins(uid, 500, "HuntRace")
        cf.buy_item(uid, "HuntRace", "kiem_go", 1)
        with ThreadPoolExecutor(max_workers=10) as ex:
            results = list(ex.map(lambda _: cf.do_hunting(uid, "HuntRace")[0], range(10)))
        self.assertEqual(results.count(True), 1)

    def test_buy_sell_record_exact_tx_amounts_and_qty_cap(self):
        uid = "800012"
        cf.add_coins(uid, 1000, "TxBuyer")
        ok_cap, _ = cf.buy_item(uid, "TxBuyer", "kiem_go", 1001)
        self.assertFalse(ok_cap)
        ok_buy, _ = cf.buy_item(uid, "TxBuyer", "kiem_go", 1)
        self.assertTrue(ok_buy)
        txs = cf.get_tx_history(uid, 5)
        self.assertEqual(txs[0]["tx_type"], "buy")
        self.assertEqual(int(txs[0]["amount"]), -180)
        cf.add_inventory_item(uid, "ca_ro", 2)
        ok_sell, _ = cf.sell_item(uid, "TxBuyer", "ca_ro", 2)
        self.assertTrue(ok_sell)
        txs2 = cf.get_tx_history(uid, 5)
        self.assertEqual(txs2[0]["tx_type"], "sell")
        self.assertEqual(int(txs2[0]["amount"]), 36)

    def test_first_login_event_10k_atomic_once(self):
        from concurrent.futures import ThreadPoolExecutor
        uid = "800020"
        w0 = cf.get_or_create_wallet(uid, "Newbie")
        start_bal = int(w0["balance"])
        with ThreadPoolExecutor(max_workers=10) as ex:
            results = list(ex.map(lambda _: cf.claim_first_login_event(uid, "Newbie")[0], range(10)))
        self.assertEqual(results.count(True), 1)
        w1 = cf.get_or_create_wallet(uid, "Newbie")
        self.assertEqual(int(w1["balance"]), start_bal + 10_000)
        txs = cf.get_tx_history(uid, 5)
        self.assertEqual(txs[0]["tx_type"], "event")
        self.assertEqual(int(txs[0]["amount"]), 10_000)

    def test_admin_add_sub_xu_commands(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import core.commands as cmd_mod

        sent = []
        class _FakeChan:
            id = 1576471010553626624
            async def send(self, text):
                sent.append(text)

        target = SimpleNamespace(id=777001, name="MemberA", display_name="MemberA")
        admin_user = SimpleNamespace(id=111001, name="Admin", display_name="Admin")
        normal_user = SimpleNamespace(id=222001, name="User", display_name="User")

        msg_denied = SimpleNamespace(author=normal_user, channel=_FakeChan(), mentions=[target])
        with patch.object(cmd_mod, "has_admin_sync_permission", return_value=False):
            handled = asyncio.run(cmd_mod.handle_admin_commands(msg_denied, "scongxu @MemberA 500", "scongxu @membera 500"))
        self.assertTrue(handled)
        self.assertIn("ban quản trị", sent[-1])

        w0 = cf.get_or_create_wallet("777001", "MemberA")
        start_bal = int(w0["balance"])
        msg_add = SimpleNamespace(author=admin_user, channel=_FakeChan(), mentions=[target])
        with patch.object(cmd_mod, "has_admin_sync_permission", return_value=True):
            asyncio.run(cmd_mod.handle_admin_commands(msg_add, "scongxu @MemberA 5k Thuong event", "scongxu @membera 5k thuong event"))
        self.assertEqual(int(cf.get_or_create_wallet("777001", "MemberA")["balance"]), start_bal + 5000)

        msg_sub = SimpleNamespace(author=admin_user, channel=_FakeChan(), mentions=[target])
        with patch.object(cmd_mod, "has_admin_sync_permission", return_value=True):
            asyncio.run(cmd_mod.handle_admin_commands(msg_sub, "sadminxu - @MemberA 2000 Phat", "sadminxu - @membera 2000 phat"))
        self.assertEqual(int(cf.get_or_create_wallet("777001", "MemberA")["balance"]), start_bal + 3000)

        txs = cf.get_tx_history("777001", 5)
        self.assertEqual(txs[0]["tx_type"], "admin_sub")
        self.assertEqual(int(txs[0]["amount"]), -2000)

    def test_admin_xu_boundary_bot_guard_and_atomic_clamp(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import core.commands as cmd_mod

        sent = []
        class _FakeChan:
            id = 1576471010553626624
            async def send(self, text):
                sent.append(text)

        # Prefix boundary: scongxutest must NOT match admin command
        user = SimpleNamespace(id=222001, name="User", display_name="User", bot=False)
        msg_wrong = SimpleNamespace(author=user, channel=_FakeChan(), mentions=[])
        handled = asyncio.run(cmd_mod.handle_admin_commands(msg_wrong, "scongxutest", "scongxutest"))
        self.assertFalse(handled)

        # Bot target rejected
        bot_target = SimpleNamespace(id=999888, name="SomeBot", display_name="SomeBot", bot=True)
        msg_bot = SimpleNamespace(author=user, channel=_FakeChan(), mentions=[bot_target])
        with patch.object(cmd_mod, "has_admin_sync_permission", return_value=True):
            handled_bot = asyncio.run(cmd_mod.handle_admin_commands(msg_bot, "scongxu @SomeBot 100", "scongxu @somebot 100"))
        self.assertTrue(handled_bot)
        self.assertIn("bot", sent[-1].lower())

        # Atomic adjust clamps at 0 and returns exact delta
        b0, d0, a0 = cf.admin_adjust_coins("777099", "ClampUser", -999999)
        self.assertEqual(a0, 0)
        self.assertEqual(d0, -b0)

if __name__ == "__main__":
    unittest.main(verbosity=2)
