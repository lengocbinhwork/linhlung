"""Test cho gói nâng cấp v17: nhãn tiền tệ, quản trị 5 tiền tệ & Bảng Điều Khiển Admin.

Bao phủ 4 nhóm yêu cầu:
1. 4 nhãn còn sót ở Phần 1 (Ticket/Orbs/KCT nạp) đã đổi đúng.
2. ``admin_adjust_currency`` cộng/trừ nguyên tử đủ 5 loại tiền, không âm.
3. ``admin_gift_all`` phát nhiều ví, loại trừ bot/ID rác, tổng đúng.
4. Callback của bảng điều khiển từ chối người không phải admin + Persistent View
   ``timeout=None`` với custom_id cố định & duy nhất.
"""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import asyncio
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import core.config as config
import services.db_core as db_core
import economy.economy_plus as ep

ROOT = Path(__file__).resolve().parent.parent

ADMIN_ID = 42424242
NON_ADMIN_ID = 999000111


# ==============================================================================
# Discord giả lập tối giản (không cần kết nối mạng)
# ==============================================================================
class _FakeResponse:
    def __init__(self):
        self.done = False
        self.messages = []
        self.modals = []
        self.deferred = 0

    def is_done(self):
        return self.done

    async def send_message(self, content=None, **kwargs):
        self.done = True
        self.messages.append((content, kwargs))

    async def defer(self, **kwargs):
        self.done = True
        self.deferred += 1

    async def send_modal(self, modal):
        self.done = True
        self.modals.append(modal)


class _FakeFollowup:
    def __init__(self):
        self.messages = []

    async def send(self, content=None, **kwargs):
        self.messages.append((content, kwargs))


class _FakeEphemeralMessage:
    def __init__(self):
        self.edits = []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)


class _FakeInteraction:
    def __init__(self, user_id=NON_ADMIN_ID, channel_id=777):
        self.user = SimpleNamespace(id=user_id, display_name=f"User{user_id}", name=f"User{user_id}")
        self.response = _FakeResponse()
        self.followup = _FakeFollowup()
        self.channel_id = channel_id
        self.guild = None
        self.client = None
        self.message = _FakeEphemeralMessage()
        self.edits = []

    async def edit_original_response(self, **kwargs):
        self.edits.append(kwargs)


class _FakePanelMessage:
    def __init__(self, message_id=555):
        self.id = message_id
        self.edits = []
        self.pin_count = 0

    async def edit(self, **kwargs):
        self.edits.append(kwargs)

    async def pin(self, reason=None):
        self.pin_count += 1


class _FakeChannel:
    def __init__(self, existing=None):
        self.id = 777
        self._existing = existing
        self.sent = []
        self.fetched = []

    async def fetch_message(self, message_id):
        self.fetched.append(message_id)
        return self._existing

    async def send(self, **kwargs):
        message = _FakePanelMessage(999)
        self.sent.append((kwargs, message))
        return message


class _FakeBot:
    def __init__(self, channel=None):
        self._channel = channel or _FakeChannel()
        self.views = []

    def get_channel(self, channel_id):
        return self._channel

    def add_view(self, view):
        self.views.append(view)


class _DbTest(unittest.TestCase):
    """Cô lập DB sang thư mục tạm (giống tests/test_economy_plus.py)."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_admin.db")
        self._p1 = patch.object(config, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p1.start()
        self._p2.start()
        db_core.init_db()

    def tearDown(self):
        self._p1.stop()
        self._p2.stop()
        self.tmpdir.cleanup()

    def _rows(self, sql, params=()):
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            return conn.execute(sql, params).fetchall()


# ==============================================================================
# 1) Bốn nhãn Phần 1
# ==============================================================================
class TestPart1CurrencyLabels(_DbTest):
    def test_job_detail_embed_uses_xu_and_van_ngoc_khoa(self):
        import economy.job_ui as job_ui

        embed = job_ui.build_company_detail_embed("VAPH", 3)
        desc = embed.description
        self.assertIn("Xu", desc)
        self.assertNotIn("Ticket", desc)
        self.assertIn("Văn ngọc khóa", desc)
        self.assertIn(ep.ORBS_ICON, desc)
        self.assertNotIn("Văn ngọc nạp", desc)

    def test_job_weekly_pay_inline_uses_orbs_icon(self):
        import economy.job_ui as job_ui

        info = job_ui.CORPORATIONS["VAPH"]
        text = job_ui._weekly_pay_inline(info)
        self.assertIn(ep.ORBS_ICON, text)
        self.assertIn(ep.TICKET_ICON, text)
        self.assertNotIn("Ticket", text)

    def test_contract_button_label_uses_van_ngoc_khoa(self):
        src = (ROOT / "economy" / "job_views.py").read_text(encoding="utf-8")
        self.assertIn('(phạt {pen} Văn ngọc khóa)', src)
        self.assertNotIn('phạt {pen} Orbs', src)

    def test_leaderboard_title_has_no_duplicated_currency_suffix(self):
        import economy.economy_games_service as games

        ep.add_currency("960001", "NguoiNap", "vanngocnap", 7)
        title, rows = games.get_extended_leaderboard("vanngocnap")
        self.assertEqual(title, f"{games.KCT_ICON} **BXH Văn ngọc nạp:**")
        self.assertNotIn("(Văn ngọc nạp):", title)
        self.assertTrue(rows)
        self.assertIn("Văn ngọc nạp", rows[0][1])


# ==============================================================================
# 2) admin_adjust_currency — nguyên tử, đủ 5 tiền tệ, không âm
# ==============================================================================
class TestAdminAdjustCurrency(_DbTest):
    def test_add_then_subtract_all_five_currencies(self):
        uid = "970001"
        for key in ("nganphieu", "xu", "vanngockhoa", "vanngocmay", "vanngocnap"):
            before0 = int(ep.get_multi_wallet(uid)[key])
            b, d, a = ep.admin_adjust_currency(uid, "Tester", key, 50, "Test cộng")
            self.assertEqual((b, d, a), (before0, 50, before0 + 50), key)
            self.assertEqual(int(ep.get_multi_wallet(uid)[key]), before0 + 50, key)

            b2, d2, a2 = ep.admin_adjust_currency(uid, "Tester", key, -20, "Test trừ")
            self.assertEqual((b2, d2, a2), (before0 + 50, -20, before0 + 30), key)
            self.assertEqual(int(ep.get_multi_wallet(uid)[key]), before0 + 30, key)

    def test_subtract_never_goes_negative(self):
        uid = "970002"
        ep.add_currency(uid, "Broke", "vanngocmay", 5)
        b, d, a = ep.admin_adjust_currency(uid, "Broke", "vanngocmay", -999)
        self.assertEqual(b, 5)
        self.assertEqual(d, -5)
        self.assertEqual(a, 0)
        self.assertEqual(int(ep.get_multi_wallet(uid)["vanngocmay"]), 0)
        self.assertEqual(self._rows("SELECT COUNT(*) AS c FROM economy_wallets WHERE discord_id=? AND rubies<0", (uid,))[0]["c"], 0)

    def test_xu_syncs_game_stats_and_writes_transaction(self):
        uid = "970003"
        b, d, a = ep.admin_adjust_currency(uid, "XuUser", "xu", 120, "Thưởng")
        self.assertEqual((b, d, a), (0, 120, 120))
        self.assertEqual(int(ep.get_multi_wallet(uid)["xu"]), 120)
        stats = self._rows("SELECT tickets FROM game_stats WHERE discord_id=?", (uid,))
        self.assertEqual(int(stats[0]["tickets"]), 120)

        tx = self._rows(
            "SELECT tx_type, amount, balance_after FROM game_transactions WHERE discord_id=? ORDER BY id", (uid,)
        )
        self.assertEqual(tx[0]["tx_type"], "admin_add")
        self.assertEqual(int(tx[0]["amount"]), 120)
        self.assertEqual(int(tx[0]["balance_after"]), 120)

        ep.admin_adjust_currency(uid, "XuUser", "xu", -40, "Phạt")
        self.assertEqual(int(ep.get_multi_wallet(uid)["xu"]), 80)
        self.assertEqual(int(self._rows("SELECT tickets FROM game_stats WHERE discord_id=?", (uid,))[0]["tickets"]), 80)
        tx2 = self._rows(
            "SELECT tx_type, amount, balance_after FROM game_transactions WHERE discord_id=? ORDER BY id DESC LIMIT 1",
            (uid,),
        )
        self.assertEqual(tx2[0]["tx_type"], "admin_sub")
        self.assertEqual(int(tx2[0]["amount"]), -40)
        self.assertEqual(int(tx2[0]["balance_after"]), 80)

    def test_new_wallet_and_invalid_currency(self):
        uid = "970004"
        b, d, a = ep.admin_adjust_currency(uid, "Moi", "vanngockhoa", 3)
        self.assertEqual((b, d, a), (0, 3, 3))
        with self.assertRaises(ValueError):
            ep.admin_adjust_currency(uid, "Moi", "khongtontai", 1)


# ==============================================================================
# 3) admin_gift_all — nhiều ví, loại trừ, tổng
# ==============================================================================
class TestAdminGiftAll(_DbTest):
    def test_gift_multi_wallet_excludes_and_totals(self):
        ep.add_currency("980001", "Al", "vanngockhoa", 10)
        ep.add_currency("980002", "Binh", "vanngockhoa", 20)
        ep.add_currency("980003", "Bot", "vanngockhoa", 30)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("INSERT INTO economy_wallets (discord_id, display_name) VALUES ('0', 'Rac')")
            conn.commit()

        recipients, total = ep.admin_gift_all("vanngockhoa", 25, "Quà Tết", {"980003"})
        self.assertEqual(recipients, 2)
        self.assertEqual(total, 50)
        self.assertEqual(int(ep.get_multi_wallet("980001")["vanngockhoa"]), 35)
        self.assertEqual(int(ep.get_multi_wallet("980002")["vanngockhoa"]), 45)
        self.assertEqual(int(ep.get_multi_wallet("980003")["vanngockhoa"]), 30)
        self.assertEqual(int(ep.get_multi_wallet("0")["vanngockhoa"]), 0)

        tx = self._rows("SELECT tx_type, amount FROM game_transactions WHERE tx_type='admin_gift'")
        self.assertEqual(len(tx), 2)
        self.assertTrue(all(int(r["amount"]) == 25 for r in tx))

    def test_gift_excludes_registered_bot_ids(self):
        ep.add_currency("980021", "Nguoi", "nganphieu", 0)
        ep.add_currency("980099", "Bot", "nganphieu", 0)
        before_bot = int(ep.get_multi_wallet("980099")["nganphieu"])
        fake_bot = SimpleNamespace(user=SimpleNamespace(id=980099))
        with patch.dict("services.discord_sender._BOT_CLIENTS", {"cmd_bot": fake_bot}):
            recipients, total = ep.admin_gift_all("nganphieu", 10, "Event")
        self.assertEqual(recipients, 1)
        self.assertEqual(total, 10)
        self.assertEqual(int(ep.get_multi_wallet("980099")["nganphieu"]), before_bot)

    def test_gift_xu_syncs_game_stats_and_rejects_bad_amount(self):
        ep.add_currency("980011", "XuA", "xu", 1)
        ep.add_currency("980012", "XuB", "xu", 2)
        recipients, total = ep.admin_gift_all("xu", 7, "Event")
        self.assertEqual(recipients, 2)
        self.assertEqual(total, 14)
        self.assertEqual(int(ep.get_multi_wallet("980011")["xu"]), 8)
        self.assertEqual(int(self._rows("SELECT tickets FROM game_stats WHERE discord_id='980011'")[0]["tickets"]), 8)

        for bad in (0, -5):
            with self.assertRaises(ValueError):
                ep.admin_gift_all("xu", bad)
        with self.assertRaises(ValueError):
            ep.admin_gift_all("khongtoten", 5)


# ==============================================================================
# 4) Bảng điều khiển admin — bảo mật + Persistent View
# ==============================================================================
class TestAdminPanelSecurity(unittest.TestCase):
    def setUp(self):
        import core.admin_panel as ap

        self.ap = ap
        self._p = patch.object(ap, "ADMIN_USER_IDS", {ADMIN_ID})
        self._p.start()

    def tearDown(self):
        self._p.stop()

    def test_non_admin_currency_select_is_rejected_ephemerally(self):
        select = self.ap.AdminCurrencySelect()
        select._values = ["xu"]
        interaction = _FakeInteraction(NON_ADMIN_ID)
        asyncio.run(select.callback(interaction))
        self.assertEqual(interaction.response.modals, [])
        self.assertEqual(len(interaction.response.messages), 1)
        content, kwargs = interaction.response.messages[0]
        self.assertIn("quản trị", content.lower())
        self.assertTrue(kwargs.get("ephemeral"))

    def test_non_admin_gift_confirm_does_not_execute(self):
        view = self.ap.AdminGiftConfirmView("vanngockhoa", 100, "Hack")
        interaction = _FakeInteraction(NON_ADMIN_ID)
        confirm = next(item for item in view.children if item.custom_id == self.ap.BTN_GIFT_CONFIRM_ID)
        asyncio.run(confirm.callback(interaction))
        self.assertEqual(interaction.response.deferred, 0)
        self.assertEqual(interaction.followup.messages, [])
        self.assertEqual(interaction.edits, [])
        self.assertTrue(interaction.response.messages[0][1].get("ephemeral"))

    def test_admin_select_opens_correct_modal(self):
        select = self.ap.AdminCurrencySelect()
        select._values = ["vnn"]
        interaction = _FakeInteraction(ADMIN_ID)
        asyncio.run(select.callback(interaction))
        self.assertEqual(len(interaction.response.modals), 1)
        modal = interaction.response.modals[0]
        self.assertEqual(modal.currency_key, "vanngocnap")

    def test_persistent_view_timeout_none_and_unique_fixed_ids(self):
        v1 = self.ap.AdminPanelView()
        v2 = self.ap.AdminPanelView()
        ids1 = [item.custom_id for item in v1.children]
        ids2 = [item.custom_id for item in v2.children]
        self.assertIsNone(v1.timeout)
        self.assertIsNone(v2.timeout)
        self.assertEqual(len(ids1), 4)
        self.assertEqual(len(set(ids1)), len(ids1), "custom_id phải duy nhất")
        self.assertEqual(ids1, ids2, "custom_id phải cố định giữa các lần khởi tạo")
        self.assertTrue(all(i.startswith(self.ap.PANEL_ID_PREFIX) for i in ids1))
        self.assertNotEqual(self.ap.BTN_GIFT_CONFIRM_ID, self.ap.BTN_GIFT_CANCEL_ID)
        for item_id in ids1 + [self.ap.BTN_GIFT_CONFIRM_ID, self.ap.BTN_GIFT_CANCEL_ID]:
            self.assertLessEqual(len(item_id), 100)

    def test_register_persistent_view(self):
        bot = _FakeBot()
        self.assertTrue(self.ap.register_admin_panel_view(bot))
        self.assertEqual(len(bot.views), 1)
        self.assertIsNone(bot.views[0].timeout)


class TestAdminPanelStateAndPublish(unittest.TestCase):
    def test_state_roundtrip_and_corrupt_file(self):
        import core.admin_panel as ap

        with tempfile.TemporaryDirectory() as tmp:
            state_file = os.path.join(tmp, "admin_panel_state.json")
            with patch.object(ap, "PANEL_STATE_FILE", state_file):
                self.assertTrue(ap.save_admin_panel_state(777, 555))
                self.assertEqual(ap.load_admin_panel_state(), {"channel_id": 777, "message_id": 555})
                Path(state_file).write_text("{broken", encoding="utf-8")
                self.assertEqual(ap.load_admin_panel_state(), {})

    def test_publish_edits_existing_message_instead_of_spamming(self):
        import core.admin_panel as ap

        existing = _FakePanelMessage(555)
        channel = _FakeChannel(existing)
        bot = _FakeBot(channel)
        saved = {}
        with (
            patch.object(ap, "ADMIN_CMD_CHANNEL_ID", 777),
            patch.object(ap, "load_admin_panel_state", return_value={"channel_id": 777, "message_id": 555}),
            patch.object(ap, "save_admin_panel_state", side_effect=lambda c, m: saved.update({"c": c, "m": m}) or True),
        ):
            result = asyncio.run(ap.publish_admin_panel(bot))
        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "edited")
        self.assertEqual(result["message_id"], 555)
        self.assertEqual(channel.sent, [], "Không được đăng tin mới khi tin cũ còn")
        self.assertEqual(len(existing.edits), 1)
        self.assertIsNotNone(existing.edits[0].get("embed"))
        self.assertIsNotNone(existing.edits[0].get("view"))
        self.assertGreaterEqual(existing.pin_count, 1)
        self.assertEqual(saved, {"c": 777, "m": 555})

    def test_publish_rebuild_sends_new_message(self):
        import core.admin_panel as ap

        channel = _FakeChannel(_FakePanelMessage(555))
        bot = _FakeBot(channel)
        with (
            patch.object(ap, "ADMIN_CMD_CHANNEL_ID", 777),
            patch.object(ap, "load_admin_panel_state", return_value={"channel_id": 777, "message_id": 555}),
            patch.object(ap, "save_admin_panel_state", return_value=True),
        ):
            result = asyncio.run(ap.publish_admin_panel(bot, rebuild=True))
        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "sent")
        self.assertEqual(len(channel.sent), 1)
        self.assertEqual(channel.fetched, [])

    def test_publish_fails_cleanly_without_channel(self):
        import core.admin_panel as ap

        bot = SimpleNamespace(get_channel=lambda _cid: None)
        with patch.object(ap, "ADMIN_CMD_CHANNEL_ID", 777):
            result = asyncio.run(ap.publish_admin_panel(bot))
        self.assertFalse(result["ok"])
        self.assertIn("kênh", result["error"])


class TestAdminGiftFlow(_DbTest):
    def setUp(self):
        super().setUp()
        import core.admin_panel as ap

        self.ap = ap
        self._p = patch.object(ap, "ADMIN_USER_IDS", {ADMIN_ID})
        self._p.start()

    def tearDown(self):
        self._p.stop()
        super().tearDown()

    def test_two_step_gift_confirm(self):
        ep.add_currency("990001", "Al", "vanngockhoa", 1)
        modal = self.ap.AdminGiftModal("vanngockhoa")
        modal.amount_input._value = "25"
        modal.reason_input._value = "Quà test"

        step1 = _FakeInteraction(ADMIN_ID)
        asyncio.run(modal.on_submit(step1))
        modal_msg = step1.response.messages[0][1]
        self.assertIn("XÁC NHẬN", step1.response.messages[0][0])
        self.assertIsNotNone(modal_msg.get("view"))
        self.assertEqual(int(ep.get_multi_wallet("990001")["vanngockhoa"]), 1, "Chưa xác nhận thì chưa phát")

        step2 = _FakeInteraction(ADMIN_ID)
        confirm = next(
            item for item in modal_msg["view"].children if item.custom_id == self.ap.BTN_GIFT_CONFIRM_ID
        )
        asyncio.run(confirm.callback(step2))
        self.assertEqual(int(ep.get_multi_wallet("990001")["vanngockhoa"]), 26)
        self.assertTrue(step2.edits)
        self.assertIn("TẶNG QUÀ ALL", step2.edits[-1]["content"])

    def test_cancel_confirm_does_not_gift(self):
        ep.add_currency("990002", "Binh", "vanngockhoa", 2)
        view = self.ap.AdminGiftConfirmView("vanngockhoa", 50, "Huy")
        interaction = _FakeInteraction(ADMIN_ID)
        cancel = next(item for item in view.children if item.custom_id == self.ap.BTN_GIFT_CANCEL_ID)
        asyncio.run(cancel.callback(interaction))
        self.assertEqual(int(ep.get_multi_wallet("990002")["vanngockhoa"]), 2)
        self.assertIn("Đã hủy", interaction.edits[-1]["content"])

    def test_non_admin_modal_submit_rejected(self):
        modal = self.ap.AdminGiftModal("xu")
        modal.amount_input._value = "10"
        interaction = _FakeInteraction(NON_ADMIN_ID)
        asyncio.run(modal.on_submit(interaction))
        self.assertEqual(interaction.response.messages[0][1].get("ephemeral"), True)
        self.assertNotIn("view", interaction.response.messages[0][1])


# ==============================================================================
# 5) Lệnh prefix sadmintien / sadminquall / ssetupadmin
# ==============================================================================
class TestAdminPrefixCommands(_DbTest):
    def _run(self, text):
        import core.commands as cmd_mod

        sent = []

        class _Chan:
            id = 777

            async def send(self, content=None, **kwargs):
                sent.append(str(content))

        author = SimpleNamespace(id=ADMIN_ID, display_name="Admin", name="Admin", bot=False)
        message = SimpleNamespace(author=author, channel=_Chan(), mentions=[], guild=None)
        handled = asyncio.run(cmd_mod.handle_admin_commands(message, text, text.lower()))
        return handled, sent

    def setUp(self):
        super().setUp()
        self._p = patch("core.commands.has_admin_sync_permission", return_value=True)
        self._p.start()

    def tearDown(self):
        self._p.stop()
        super().tearDown()

    def test_prefix_sadmintien_cong_va_tru(self):
        ep.add_currency("995001", "Al", "vanngocmay", 4)
        target = SimpleNamespace(id=995001, display_name="Al", name="Al", bot=False)
        import core.commands as cmd_mod

        sent = []

        class _Chan:
            id = 777

            async def send(self, content=None, **kwargs):
                sent.append(str(content))

        author = SimpleNamespace(id=ADMIN_ID, display_name="Admin", name="Admin", bot=False)
        message = SimpleNamespace(author=author, channel=_Chan(), mentions=[target], guild=None)
        handled = asyncio.run(cmd_mod.handle_admin_commands(message, "sadmintien + @Al 5k vnm Quà", "sadmintien + @al 5k vnm quà"))
        self.assertTrue(handled)
        self.assertEqual(int(ep.get_multi_wallet("995001")["vanngocmay"]), 5004)
        self.assertIn("Văn ngọc mây", sent[-1])
        self.assertIn("cộng", sent[-1])

        sent.clear()
        handled = asyncio.run(cmd_mod.handle_admin_commands(message, "sadmintien - @Al 4 vnm", "sadmintien - @al 4 vnm"))
        self.assertTrue(handled)
        self.assertEqual(int(ep.get_multi_wallet("995001")["vanngocmay"]), 5000)
        self.assertIn("trừ", sent[-1])

    def test_prefix_sadminquall(self):
        ep.add_currency("995011", "A", "nganphieu", 0)
        ep.add_currency("995012", "B", "nganphieu", 0)
        handled, sent = self._run("sadminquall 30 np Quà all")
        self.assertTrue(handled)
        self.assertIn("TẶNG QUÀ ALL", sent[-1])
        self.assertIn("Số người nhận", sent[-1])
        self.assertGreaterEqual(int(ep.get_multi_wallet("995011")["nganphieu"]), 30)
        self.assertGreaterEqual(int(ep.get_multi_wallet("995012")["nganphieu"]), 30)

    def test_prefix_rejects_wrong_syntax(self):
        handled, sent = self._run("sadmintien xu")
        self.assertTrue(handled)
        self.assertIn("Cú pháp", sent[-1])

    def test_non_admin_cannot_use_currency_commands(self):
        import core.commands as cmd_mod

        self._p.stop()
        self._p = patch("core.commands.has_admin_sync_permission", return_value=False)
        self._p.start()

        sent = []

        class _Chan:
            id = 777

            async def send(self, content=None, **kwargs):
                sent.append(str(content))

        author = SimpleNamespace(id=NON_ADMIN_ID, display_name="Guest", name="Guest", bot=False)
        message = SimpleNamespace(author=author, channel=_Chan(), mentions=[], guild=None)
        handled = asyncio.run(cmd_mod.handle_admin_commands(message, "sadminquall 10 np", "sadminquall 10 np"))
        self.assertTrue(handled)
        self.assertIn("quản trị", sent[-1].lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
