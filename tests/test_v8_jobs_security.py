"""Hồi quy Sprint 2 (B4-03/04/09/10/11/13) — viết theo TDD trước khi vá.

Mỗi lớp test khoá đúng một lỗ hổng đã nêu trong báo cáo V6.1:
- B4-03/B4-04: hệ việc làm legacy không được vượt hợp đồng v2, không trả lương 2 lần,
  phạt nghỉ sớm không được xoá nợ, rút lương phải đủ 7 ngày.
- B4-09: trần số tiền 1e15 cho mọi đường nhập.
- B4-10: 6 lệnh quản trị không được để AI xử lý như chat.
- B4-11: deploy_panel tuần tự hoá + ssyncbaodanh chạy được từ bảng admin.
- B4-13: cờ đăng ký chỉ bật khi đăng ký thành công.
"""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import asyncio
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import core.config as config
import services.db_core as db_core
import economy.economy_plus as ep
import economy.job_ui as job_ui
import economy.community_bank as bank
import community.community_games as cg

ROOT = Path(__file__).resolve().parents[1]


def _now_ts() -> float:
    return time.time()


class _TempDB(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_v8.db")
        self._patches = [
            patch.object(config, "DB_PATH", self.db_path),
            patch.object(db_core, "DB_PATH", self.db_path),
        ]
        for p in self._patches:
            p.start()
        db_core.init_db()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self.tmpdir.cleanup()

    def _seed_job(self, uid: str, *, company: str = "VAPH", contract_days: int = 10,
                  penalty: int = 300, joined_ts: float | None = None,
                  unpaid: float = 0.0) -> None:
        joined = _now_ts() if joined_ts is None else joined_ts
        with db_core._connect() as conn:
            conn.execute("DELETE FROM user_jobs WHERE discord_id = ?", (uid,))
            conn.execute(
                "INSERT INTO user_jobs (discord_id, company, position_idx, shifts, xp, updated_at,"
                " contract_days, penalty_orbs, joined_ts, left_ts, last_company, weekly_orbs, status,"
                " total_orbs, probation_orbs, total_salary_orbs, unpaid_salary_orbs, week_key)"
                " VALUES (?, ?, 0, 0, 0, ?, ?, ?, ?, 0, '', 0, 'probation', 0, 0, 0, ?, '')",
                (uid, company, ep._now_iso(), contract_days, penalty, joined, unpaid),
            )

    def _orbs(self, uid: str) -> int:
        with db_core._connect() as conn:
            row = conn.execute("SELECT orbs FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            return int(row["orbs"]) if row else 0


class TestLegacyJobsClosed(_TempDB):
    """B4-03/B4-04: không vượt hợp đồng, không trả lương 2 lần, phạt không bị xoá nợ."""

    def test_apply_job_tu_choi_khi_dang_co_hop_dong_v2(self):
        self._seed_job("u1", company="VAPH", contract_days=10)
        ok, msg = ep.apply_job("u1", "Alice", "SUSI")
        self.assertFalse(ok, "Đang có hợp đồng v2 mà vẫn đổi công ty để trốn phạt")
        self.assertIn("hợp đồng", msg.lower())

    def test_apply_job_moi_xoa_sach_trang_thai_hop_dong_cu(self):
        ok, _ = ep.apply_job("u2", "Bob", "SUSI")
        self.assertTrue(ok)
        with db_core._connect() as conn:
            row = conn.execute("SELECT * FROM user_jobs WHERE discord_id = 'u2'").fetchone()
        self.assertEqual(int(row["contract_days"] or 0), 0)
        self.assertEqual(int(row["penalty_orbs"] or 0), 0)
        self.assertEqual(float(row["joined_ts"] or 0.0), 0.0)
        self.assertEqual(float(row["unpaid_salary_orbs"] or 0.0), 0.0)

    def test_swork_va_luong_hop_dong_khong_tra_hai_lan(self):
        # swork là lệnh làm ca hợp lệ (tài liệu hoá) nhưng phải dùng chung cooldown với
        # lệnh riêng của công ty, nếu không sẽ ăn lương 2 lần trong cùng 1 phút.
        self._seed_job("u3", company="VAPH", contract_days=10)
        ep.add_currency("u3", "Carol", "nganphieu", 500)
        ok1, _ = ep.do_work_shift("u3", "Carol")
        self.assertTrue(ok1)
        with db_core._connect() as conn:
            row = conn.execute(
                "SELECT ready_ts FROM game_cooldowns WHERE discord_id = 'u3' AND action = 'job_VAPH'"
            ).fetchone()
        self.assertIsNotNone(row, "swork chưa ghi cooldown chung job_VAPH")

    def test_work_legacy_dung_chung_cooldown_voi_v2(self):
        ep.apply_job("u4", "Dan", "SUSI")
        with db_core._connect() as conn:
            conn.execute(
                "INSERT INTO game_cooldowns (discord_id, action, ready_ts) VALUES ('u4', 'job_SUSI', ?)"
                " ON CONFLICT(discord_id, action) DO UPDATE SET ready_ts = excluded.ready_ts",
                (time.time() + 300,),
            )
        ok, msg = ep.do_work_shift("u4", "Dan")
        self.assertFalse(ok, "swork dùng khoá cooldown riêng nên trả lương 2 lần với sjob*")
        self.assertIn("nghỉ giữa ca", msg)

    def test_cooldown_theo_cong_ty_lay_tu_bang_that(self):
        # V7 đã đồng bộ hồi chiêu về 1 phút/công ty; text quảng cáo phải khớp cấu hình.
        cd = ep._work_cooldown_sec("VAPH")
        self.assertEqual(cd, float(job_ui.CORPORATIONS["VAPH"]["work_cd_sec"]))
        self.assertIn("1 phút", ep.get_job_list_text())
        self.assertNotIn("10 phút", ep.get_job_list_text())

    def test_resign_khong_du_orbs_thi_khong_xoa_no(self):
        self._seed_job("u5", company="VAPH", contract_days=10, penalty=300)
        ep.add_currency("u5", "Eve", "vanngockhoa", 10)
        ok, msg = job_ui.resign_job("u5", "Eve")
        self.assertFalse(ok, "Phạt nghỉ sớm bị kẹp MAX(0,...) nên xoá nợ được")
        self.assertIn("300", msg)
        with db_core._connect() as conn:
            row = conn.execute("SELECT company FROM user_jobs WHERE discord_id = 'u5'").fetchone()
        self.assertEqual(str(row["company"]), "VAPH", "Nghỉ thất bại nhưng vẫn bị cho nghỉ việc")

    def test_resign_du_orbs_thi_tru_dung_phat(self):
        self._seed_job("u6", company="VAPH", contract_days=10, penalty=300)
        ep.add_currency("u6", "Fay", "vanngockhoa", 400)
        ok, _ = job_ui.resign_job("u6", "Fay")
        self.assertTrue(ok)
        self.assertEqual(self._orbs("u6"), 100)

    def test_rut_luong_phai_du_7_ngay(self):
        self._seed_job("u7", company="VAPH", contract_days=10, joined_ts=time.time() - 86400, unpaid=50)
        ok, msg = job_ui.withdraw_job_salary("u7", "Gia")
        self.assertFalse(ok, "Rút lương bỏ qua gate 7 ngày (chỉ ghi trong text UI)")
        self.assertIn("7 ngày", msg)

    def test_rut_luong_sau_7_ngay_duoc_phep(self):
        self._seed_job("u8", company="VAPH", contract_days=10, joined_ts=time.time() - 8 * 86400, unpaid=50)
        ok, _ = job_ui.withdraw_job_salary("u8", "Huy")
        self.assertTrue(ok)
        self.assertEqual(self._orbs("u8"), 50)


class TestAmountCeiling(_TempDB):
    """B4-09: mọi đầu vào tiền tệ phải có trần 1e15, tránh tràn SQLite int64."""

    def test_parse_amount_tu_choi_so_khong_lo(self):
        self.assertIsNone(ep.parse_amount_token("9" * 20))
        self.assertIsNone(ep.parse_amount_token("1" + "0" * 16))
        self.assertEqual(ep.parse_amount_token("1000000000000000"), 10**15)

    def test_parse_amount_van_clamp_theo_max(self):
        self.assertEqual(ep.parse_amount_token("500", 100), 100)

    def test_bet_token_tu_choi_so_khong_lo(self):
        self.assertIsNone(cg._parse_bet_token("9" * 20))
        self.assertEqual(cg._parse_bet_token("15k"), 15_000)

    def test_bank_tu_choi_so_khong_lo(self):
        bank.open_bank_account("u9", "Kim")
        ep.add_currency("u9", "Kim", "nganphieu", 100)
        ok, msg = bank.bank_deposit("u9", "Kim", "9" * 20)
        self.assertFalse(ok)
        self.assertIn("hợp lệ", msg)


class TestAdminSuppression(unittest.TestCase):
    """B4-10: 6 lệnh quản trị tiền tệ không được để AI trả lời như chat."""

    def test_sau_lenh_quan_tri_deu_bi_chan(self):
        from core import bot as bot_mod

        samples = [
            "sadmintien + <@123> 100 np",
            "sadminquall 100 np",
            "scongxu <@123> 5",
            "struxu <@123> 5",
            "sadminxu + <@123> 5",
            "ssetupadmin",
        ]
        for text in samples:
            self.assertTrue(bot_mod._is_admin_or_lookup_cmd_text(text), f"AI vẫn trả lời lệnh: {text}")

    def test_bang_lenh_lay_tu_nguon_chuan(self):
        from core import bot as bot_mod, commands

        names = bot_mod._admin_command_names()
        self.assertTrue(set(commands.ADMIN_GROUP_CMDS) <= names)
        self.assertTrue(set(commands.ADMIN_GROUP_EXACT_CURRENCY) <= names)


class TestPanelDeploySafety(unittest.TestCase):
    """B4-11: deploy_panel có khoá; ssyncbaodanh chạy được từ bảng admin."""

    def test_deploy_panel_tuan_tu_hoa_khong_dang_hai_bang(self):
        from shared.panel_publisher import deploy_panel

        state: dict[str, int] = {}
        sent = []

        class _Msg:
            id = 777

            async def edit(self, **_kw):
                return None

            async def pin(self, **_kw):
                return None

        class _Channel:
            id = 555

            async def send(self, **_kw):
                await asyncio.sleep(0.02)
                sent.append(_Msg())
                return sent[-1]

            async def fetch_message(self, mid):
                for m in sent:
                    if m.id == mid:
                        return m
                raise RuntimeError("not found")

        class _Bot:
            def get_channel(self, cid):
                return _Channel()

        async def _run():
            return await asyncio.gather(
                deploy_panel(_Bot(), embed=object(), view=object(), target_channel_id=555,
                             state_loader=lambda: dict(state),
                             state_saver=lambda cid, mid: state.update({"channel_id": cid, "message_id": mid}) or True,
                             label="TEST"),
                deploy_panel(_Bot(), embed=object(), view=object(), target_channel_id=555,
                             state_loader=lambda: dict(state),
                             state_saver=lambda cid, mid: state.update({"channel_id": cid, "message_id": mid}) or True,
                             label="TEST"),
            )

        asyncio.run(_run())
        self.assertEqual(len(sent), 1, "Hai lần deploy song song tạo 2 bảng ghim")

    def test_publish_admin_panel_dung_deploy_panel(self):
        import core.admin_panel as admin_panel

        stub = AsyncMock(return_value={"ok": True, "action": "edited", "message_id": 1})
        if admin_panel.discord is None:
            self.skipTest("Thiếu discord.py")
        with patch.object(admin_panel, "deploy_panel", stub):
            res = asyncio.run(admin_panel.publish_admin_panel(object(), 123, rebuild=False))
        self.assertTrue(res["ok"])
        self.assertTrue(stub.await_count == 1)
        kwargs = stub.await_args.kwargs
        self.assertEqual(kwargs["label"], "ADMINPANEL")
        self.assertIsNotNone(kwargs["state_saver"])

    def test_ssyncbaodanh_chay_qua_lookup_handler(self):
        import core.admin_panel as admin_panel

        fake_interaction = SimpleNamespace(
            user=SimpleNamespace(id=1, name="Admin", display_name="Admin"),
            guild=None,
            channel_id=1,
            client=None,
            response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        admin_handler = AsyncMock(return_value=False)
        lookup_handler = AsyncMock(return_value=True)
        with patch("core.commands.handle_admin_commands", admin_handler), patch(
            "core.commands.handle_lookup_commands", lookup_handler
        ):
            handled = asyncio.run(admin_panel.run_admin_command(fake_interaction, "ssyncbaodanh"))
        self.assertTrue(handled, "Menu sync_baodanh vẫn không chạy được")
        self.assertEqual(lookup_handler.await_count, 1)


class TestRegistrationFlags(unittest.TestCase):
    """B4-13: cờ *_registered chỉ bật khi đăng ký thành công."""

    def test_that_bai_lan_dau_van_thu_lai_lan_sau(self):
        from core import bot as bot_mod

        calls = {"n": 0}

        class _Bot:
            def add_view(self, _view):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise ValueError("transient")
                return None

        bot = _Bot()
        bot_mod._register_persistent_ui(bot, handle_commands=True)
        self.assertFalse(getattr(bot, "admin_panel_registered", False))
        bot_mod._register_persistent_ui(bot, handle_commands=True)
        self.assertTrue(getattr(bot, "admin_panel_registered", False))


if __name__ == "__main__":
    unittest.main()
