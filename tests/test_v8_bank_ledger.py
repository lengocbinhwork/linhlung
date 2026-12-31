"""B4-02: giao dịch ngân hàng phải ghi được vào sổ cái chung `game_transactions`.

Mỗi thao tác tiền (gửi/rút/vay/trả/lãi) phải để lại đúng một dòng sổ cái
cùng transaction với lần cập nhật số dư, để có thể đối soát (reconcile).
"""

from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import os
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

import core.config as config
import economy.community_bank as cb
import services.db_core as db_core


class TestBankLedger(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_bank.db")
        self._p1 = patch.object(config, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p1.start()
        self._p2.start()
        db_core.init_db()
        self.uid = "u1"
        self.name = "Alice"

    def tearDown(self):
        self._p1.stop()
        self._p2.stop()
        self.tmpdir.cleanup()

    # ---------- helper truy vấn DB trực tiếp ----------
    def _wallet_balance(self) -> int:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT balance FROM economy_wallets WHERE discord_id = ?", (self.uid,)
            ).fetchone()
        return int(row[0]) if row else 0

    def _deposit_balance(self) -> int:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT deposit_balance FROM bank_accounts WHERE discord_id = ?", (self.uid,)
            ).fetchone()
        return int(row[0]) if row else 0

    def _loan_balance(self) -> int:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT loan_balance FROM bank_accounts WHERE discord_id = ?", (self.uid,)
            ).fetchone()
        return int(row[0]) if row else 0

    def _tx_rows(self, tx_type: str | None = None) -> list[dict]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            sql = "SELECT * FROM game_transactions WHERE discord_id = ?"
            params: list[object] = [self.uid]
            if tx_type is not None:
                sql += " AND tx_type = ?"
                params.append(tx_type)
            sql += " ORDER BY id"
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def _open_bank(self, balance: int = 100) -> None:
        # Ví mới được tạo với 100 Ngân phiếu; nâng lên nếu test cần số lớn hơn.
        cb.get_or_create_wallet(self.uid, self.name)
        ok, _msg = cb.open_bank_account(self.uid, self.name)
        self.assertTrue(ok)
        if balance != 100:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    "UPDATE economy_wallets SET balance = ? WHERE discord_id = ?", (balance, self.uid)
                )

    def _rewind_interest(self, days: int = 2) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "UPDATE bank_accounts SET last_interest_ts = ? WHERE discord_id = ?",
                (time.time() - days * 86400, self.uid),
            )

    # ---------- gửi tiền ----------
    def test_deposit_ghi_mot_dong_ledger_am(self):
        self._open_bank()
        self.assertEqual(self._wallet_balance(), 100)
        ok, _msg = cb.bank_deposit(self.uid, self.name, 100)
        self.assertTrue(ok)
        wallet_after = self._wallet_balance()
        self.assertEqual(wallet_after, 0)
        self.assertEqual(self._deposit_balance(), 100)

        rows = self._tx_rows("bank_deposit")
        self.assertEqual(len(rows), 1, f"phải có đúng 1 dòng bank_deposit, thực tế: {rows}")
        row = rows[0]
        self.assertEqual(row["amount"], -100)
        self.assertEqual(row["balance_after"], wallet_after)
        self.assertIn("gửi", row["note"])

    # ---------- rút tiền ----------
    def test_withdraw_ghi_ledger_duong(self):
        self._open_bank()
        ok_dep, _ = cb.bank_deposit(self.uid, self.name, 100)
        self.assertTrue(ok_dep)
        ok, _msg = cb.bank_withdraw(self.uid, self.name, 40)
        self.assertTrue(ok)
        self.assertEqual(self._wallet_balance(), 40)
        self.assertEqual(self._deposit_balance(), 60)

        rows = self._tx_rows("bank_withdraw")
        self.assertEqual(len(rows), 1, f"phải có đúng 1 dòng bank_withdraw, thực tế: {rows}")
        self.assertEqual(rows[0]["amount"], 40)
        self.assertEqual(rows[0]["balance_after"], self._wallet_balance())

    # ---------- vay / trả nợ ----------
    def test_borrow_repay_ghi_ledger(self):
        self._open_bank()
        ok_b, _ = cb.bank_borrow(self.uid, self.name, 30)
        self.assertTrue(ok_b)
        self.assertEqual(self._wallet_balance(), 130)

        borrow_rows = self._tx_rows("bank_borrow")
        self.assertEqual(len(borrow_rows), 1, f"phải có đúng 1 dòng bank_borrow, thực tế: {borrow_rows}")
        self.assertEqual(borrow_rows[0]["amount"], 30)
        self.assertEqual(borrow_rows[0]["balance_after"], self._wallet_balance())

        ok_r, _ = cb.bank_repay(self.uid, self.name, 10)
        self.assertTrue(ok_r)
        self.assertEqual(self._wallet_balance(), 120)

        repay_rows = self._tx_rows("bank_repay")
        self.assertEqual(len(repay_rows), 1, f"phải có đúng 1 dòng bank_repay, thực tế: {repay_rows}")
        self.assertEqual(repay_rows[0]["amount"], -10)
        self.assertEqual(repay_rows[0]["balance_after"], self._wallet_balance())

    # ---------- lãi tiết kiệm ----------
    def test_interest_accrual_ghi_ledger_duong(self):
        self._open_bank(balance=2000)
        ok_dep, _ = cb.bank_deposit(self.uid, self.name, 1000)
        self.assertTrue(ok_dep)
        self._rewind_interest(2)

        dep_before = self._deposit_balance()
        wallet = self._wallet_balance()
        ok, _msg = cb.get_bank_status(self.uid, self.name)
        self.assertTrue(ok)
        dep_after = self._deposit_balance()
        self.assertGreater(dep_after, dep_before, "lãi kép phải làm tăng tiền gửi")

        rows = self._tx_rows("bank_interest")
        self.assertEqual(len(rows), 1, f"phải có đúng 1 dòng bank_interest, thực tế: {rows}")
        row = rows[0]
        self.assertGreater(row["amount"], 0)
        self.assertEqual(row["amount"], dep_after - dep_before)
        self.assertEqual(row["balance_after"], wallet)
        self.assertIn("lãi", row["note"])

    # ---------- lãi vay ----------
    def test_loan_interest_ghi_ledger_am(self):
        self._open_bank()
        ok_b, _ = cb.bank_borrow(self.uid, self.name, 100)
        self.assertTrue(ok_b)
        self._rewind_interest(2)

        loan_before = self._loan_balance()
        wallet = self._wallet_balance()
        ok, _msg = cb.get_bank_status(self.uid, self.name)
        self.assertTrue(ok)
        loan_after = self._loan_balance()
        self.assertGreater(loan_after, loan_before, "lãi vay phải làm tăng dư nợ")

        rows = self._tx_rows("bank_loan_interest")
        self.assertEqual(len(rows), 1, f"phải có đúng 1 dòng bank_loan_interest, thực tế: {rows}")
        row = rows[0]
        # Quy ước dấu: âm = chi phí phát sinh (dư nợ tăng) như khi tiền rời ví.
        self.assertEqual(row["amount"], -(loan_after - loan_before))
        self.assertEqual(row["balance_after"], wallet)
        self.assertIn("lãi", row["note"])

    # ---------- ledger lỗi không được làm hỏng giao dịch tiền ----------
    def test_loi_ledger_khong_lam_hong_giao_dich(self):
        self._open_bank()
        with patch.object(cb, "_insert_tx_row_locked", side_effect=sqlite3.Error("boom")):
            with self.assertLogs("linhlung.community_bank", level="WARNING"):
                ok, msg = cb.bank_deposit(self.uid, self.name, 100)
        self.assertTrue(ok, msg)
        # Tiền vẫn phải được cập nhật đúng dù ledger chết.
        self.assertEqual(self._wallet_balance(), 0)
        self.assertEqual(self._deposit_balance(), 100)
        self.assertEqual(self._tx_rows("bank_deposit"), [])


if __name__ == "__main__":
    unittest.main()
