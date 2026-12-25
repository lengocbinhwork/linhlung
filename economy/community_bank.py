"""Module ngân hàng (tiền gửi, lãi kép, vay/trả nợ, BXH xu) tách từ community_features.py."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import os
import time
from typing import Any

from services.db_core import _DB_LOCK, _connect

_VN_TZ = timezone(timedelta(hours=7))
COIN_ICON = (os.getenv("NGANPHIEU_ICON") or os.getenv("COIN_ICON") or "🪙").strip() or "🪙"
_BANK_DEPOSIT_RATE = 0.02
_BANK_LOAN_RATE = 0.05
_BANK_MAX_LOAN = 1000
_SEC_PER_DAY = 86400.0


def _now_iso() -> str:
    return datetime.now(_VN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def get_or_create_wallet(discord_id: str, display_name: str = "") -> dict[str, Any]:
    uid = str(discord_id)
    now_s = _now_iso()
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute("SELECT * FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            if row:
                if display_name and row["display_name"] != display_name[:80]:
                    conn.execute(
                        "UPDATE economy_wallets SET display_name = ?, updated_at = ? WHERE discord_id = ?",
                        (display_name[:80], now_s, uid),
                    )
                    row = conn.execute("SELECT * FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                return dict(row)
            conn.execute(
                "INSERT INTO economy_wallets (discord_id, display_name, balance, last_daily_date, streak, updated_at) "
                "VALUES (?, ?, 100, '', 0, ?)",
                (uid, (display_name or uid)[:80], now_s),
            )
            return dict(conn.execute("SELECT * FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone())


def record_tx(discord_id: str, tx_type: str, amount: int, balance_after: int, note: str = "") -> None:
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO game_transactions (discord_id, tx_type, amount, balance_after, note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (str(discord_id), str(tx_type)[:32], int(amount), int(balance_after), str(note)[:180], _now_iso()),
            )




def _sync_bank_interest_locked(conn, uid: str, now_t: float | None = None) -> tuple[dict[str, Any] | None, int, int, int]:
    """Tính lãi gửi & lãi vay theo số ngày đã trôi qua. Gọi bên trong _DB_LOCK."""
    row = conn.execute("SELECT * FROM bank_accounts WHERE discord_id = ?", (uid,)).fetchone()
    if not row:
        return None, 0, 0, 0
    acc = dict(row)
    t = time.time() if now_t is None else float(now_t)
    last_t = float(acc.get("last_interest_ts") or t)
    days = min(max(0, int((t - last_t) // _SEC_PER_DAY)), 3650)
    earned = 0
    loan_fee = 0
    if days > 0:
        dep = int(acc.get("deposit_balance") or 0)
        loan = int(acc.get("loan_balance") or 0)
        if dep > 0:
            earned = int((Decimal(dep) * ((Decimal("1") + Decimal(str(_BANK_DEPOSIT_RATE))) ** days - Decimal("1"))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            if earned == 0 and dep >= 25:
                earned = 1
        if loan > 0:
            loan_fee = int((Decimal(loan) * ((Decimal("1") + Decimal(str(_BANK_LOAN_RATE))) ** days - Decimal("1"))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            if loan_fee == 0 and loan >= 10:
                loan_fee = 1
        new_dep = dep + earned
        new_loan = loan + loan_fee
        new_total_int = int(acc.get("total_interest_earned") or 0) + earned
        new_last = last_t + days * _SEC_PER_DAY
        conn.execute(
            "UPDATE bank_accounts SET deposit_balance = ?, loan_balance = ?, total_interest_earned = ?, "
            "last_interest_ts = ?, updated_at = ? WHERE discord_id = ?",
            (new_dep, new_loan, new_total_int, new_last, _now_iso(), uid),
        )
        acc["deposit_balance"] = new_dep
        acc["loan_balance"] = new_loan
        acc["total_interest_earned"] = new_total_int
        acc["last_interest_ts"] = new_last
    return acc, days, earned, loan_fee


def open_bank_account(discord_id: str, display_name: str = "") -> tuple[bool, str]:
    uid = str(discord_id)
    now_s = _now_iso()
    now_t = time.time()
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute("SELECT discord_id FROM bank_accounts WHERE discord_id = ?", (uid,)).fetchone()
            if row:
                return False, f"🏦 **{display_name or uid}** đã có tài khoản ngân hàng rồi! Gõ `snganhang` (hoặc `/ngan_hang`) để kiểm tra."
            conn.execute(
                "INSERT INTO bank_accounts (discord_id, display_name, deposit_balance, loan_balance, total_interest_earned, last_interest_ts, opened_at, updated_at) "
                "VALUES (?, ?, 0, 0, 0, ?, ?, ?)",
                (uid, (display_name or uid)[:80], now_t, now_s, now_s),
            )
    return True, (
        f"🏦 **Mở tài khoản ngân hàng thành công** cho **{display_name or uid}**!\n"
        f"• Lãi suất gửi tiết kiệm: **+{int(_BANK_DEPOSIT_RATE * 100)}%/ngày** (lãi kép)\n"
        f"• Hạn mức vay: **{_BANK_MAX_LOAN:,} Ngân phiếu {COIN_ICON}** (lãi vay **+{int(_BANK_LOAN_RATE * 100)}%/ngày**)\n"
        f"• Dùng `sgui <số>`, `srut <số>`, `svay <số>`, `strano <số|all>`, `snganhang`."
    )


def get_bank_status(discord_id: str, display_name: str = "") -> tuple[bool, str]:
    uid = str(discord_id)
    w = get_or_create_wallet(uid, display_name)
    with _DB_LOCK:
        with _connect() as conn:
            acc, days, earned, loan_fee = _sync_bank_interest_locked(conn, uid)
    if acc is None:
        return False, "🏦 Bạn chưa mở tài khoản ngân hàng! Gõ `smotk` hoặc `/mo_tk` để mở miễn phí."
    int_note = ""
    if days > 0 and (earned > 0 or loan_fee > 0):
        int_note = f"\n• ✨ Vừa chốt lãi **{days} ngày**: tiết kiệm **+{earned:,} Ngân phiếu {COIN_ICON}** | lãi vay **+{loan_fee:,} Ngân phiếu {COIN_ICON}**"
    avail_loan = max(0, _BANK_MAX_LOAN - int(acc["loan_balance"]))
    return True, (
        f"🏦 **Sổ Ngân Hàng — {display_name or acc['display_name']}**\n"
        f"• Ví tiền mặt: **{int(w['balance']):,} Ngân phiếu {COIN_ICON}**\n"
        f"• Tiền gửi tiết kiệm: **{int(acc['deposit_balance']):,} Ngân phiếu {COIN_ICON}** *(lãi +{int(_BANK_DEPOSIT_RATE*100)}%/ngày)*\n"
        f"• Tổng lãi đã nhận: **+{int(acc['total_interest_earned']):,} Ngân phiếu {COIN_ICON}**\n"
        f"• Dư nợ đang vay: **{int(acc['loan_balance']):,} Ngân phiếu {COIN_ICON}** *(lãi +{int(_BANK_LOAN_RATE*100)}%/ngày | còn vay được: **{avail_loan:,} Ngân phiếu {COIN_ICON}**)*"
        f"{int_note}"
    )


def bank_deposit(discord_id: str, display_name: str, amount_raw: str | int) -> tuple[bool, str]:
    uid = str(discord_id)
    get_or_create_wallet(uid, display_name)
    is_all = isinstance(amount_raw, str) and amount_raw.strip().lower() in ("all", "tatca", "het", "hết")
    amt = 0
    if not is_all:
        try:
            amt = int(amount_raw)
        except (TypeError, ValueError):
            return False, "⚠️ Số tiền gửi không hợp lệ. Cú pháp: `sgui <số|all>`."
        if amt <= 0:
            return False, "⚠️ Số Ngân phiếu gửi phải lớn hơn 0."
    with _DB_LOCK:
        with _connect() as conn:
            acc, _days, _earned, _fee = _sync_bank_interest_locked(conn, uid)
            if acc is None:
                return False, "🏦 Bạn chưa mở tài khoản ngân hàng! Gõ `smotk` hoặc `/mo_tk` trước nhé."
            if is_all:
                bal_r = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                amt = int(bal_r["balance"]) if bal_r else 0
                if amt <= 0:
                    return False, "⚠️ Số Ngân phiếu gửi phải lớn hơn 0."
            cur = conn.execute(
                "UPDATE economy_wallets SET balance = balance - ?, updated_at = ? WHERE discord_id = ? AND balance >= ?",
                (amt, _now_iso(), uid, amt),
            )
            if cur.rowcount != 1:
                row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                cur_bal = int(row["balance"]) if row else 0
                return False, f"⚠️ Ví bạn chỉ còn **{cur_bal:,} Ngân phiếu {COIN_ICON}**, không đủ để gửi **{amt:,} Ngân phiếu {COIN_ICON}**."
            new_dep = int(acc["deposit_balance"]) + amt
            conn.execute(
                "UPDATE bank_accounts SET deposit_balance = ?, display_name = ?, updated_at = ? WHERE discord_id = ?",
                (new_dep, (display_name or uid)[:80], _now_iso(), uid),
            )
            w_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_wallet = int(w_row["balance"]) if w_row else 0
    return True, f"🏦 **{display_name or uid}** đã gửi **+{amt:,} Ngân phiếu {COIN_ICON}** vào ngân hàng! Tiền gửi: **{new_dep:,} Ngân phiếu {COIN_ICON}** | Ví còn: **{new_wallet:,} Ngân phiếu {COIN_ICON}**."


def bank_withdraw(discord_id: str, display_name: str, amount_raw: str | int) -> tuple[bool, str]:
    uid = str(discord_id)
    get_or_create_wallet(uid, display_name)
    with _DB_LOCK:
        with _connect() as conn:
            acc, _days, _earned, _fee = _sync_bank_interest_locked(conn, uid)
            if acc is None:
                return False, "🏦 Bạn chưa mở tài khoản ngân hàng! Gõ `smotk` hoặc `/mo_tk` trước nhé."
            dep = int(acc["deposit_balance"])
            if isinstance(amount_raw, str) and amount_raw.strip().lower() in ("all", "tatca", "het", "hết"):
                amt = dep
            else:
                try:
                    amt = int(amount_raw)
                except (TypeError, ValueError):
                    return False, "⚠️ Số tiền rút không hợp lệ. Cú pháp: `srut <số|all>`."
            if amt <= 0:
                return False, "⚠️ Số Ngân phiếu rút phải lớn hơn 0."
            cur = conn.execute(
                "UPDATE bank_accounts SET deposit_balance = deposit_balance - ?, updated_at = ? WHERE discord_id = ? AND deposit_balance >= ?",
                (amt, _now_iso(), uid, amt),
            )
            if cur.rowcount != 1:
                return False, f"⚠️ Tiền gửi của bạn chỉ có **{dep:,} Ngân phiếu {COIN_ICON}**, không đủ để rút **{amt:,} Ngân phiếu {COIN_ICON}**."
            conn.execute(
                "UPDATE economy_wallets SET balance = balance + ?, updated_at = ? WHERE discord_id = ?",
                (amt, _now_iso(), uid),
            )
            new_dep = dep - amt
            w_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_wallet = int(w_row["balance"]) if w_row else 0
    return True, f"🏧 **{display_name or uid}** đã rút **{amt:,} Ngân phiếu {COIN_ICON}** về ví! Tiền gửi còn: **{new_dep:,} Ngân phiếu {COIN_ICON}** | Ví hiện tại: **{new_wallet:,} Ngân phiếu {COIN_ICON}**."


def bank_borrow(discord_id: str, display_name: str, amount_raw: str | int) -> tuple[bool, str]:
    uid = str(discord_id)
    try:
        amt = int(amount_raw)
    except (TypeError, ValueError):
        return False, "⚠️ Số tiền vay không hợp lệ. Cú pháp: `svay <số>`."
    if amt <= 0:
        return False, "⚠️ Số Ngân phiếu vay phải lớn hơn 0."
    get_or_create_wallet(uid, display_name)
    with _DB_LOCK:
        with _connect() as conn:
            acc, _days, _earned, _fee = _sync_bank_interest_locked(conn, uid)
            if acc is None:
                return False, "🏦 Bạn chưa mở tài khoản ngân hàng! Gõ `smotk` hoặc `/mo_tk` trước nhé."
            cur_loan = int(acc["loan_balance"])
            avail = max(0, _BANK_MAX_LOAN - cur_loan)
            if amt > avail:
                return False, f"⚠️ Vượt hạn mức vay! Dư nợ hiện tại: **{cur_loan:,} Ngân phiếu {COIN_ICON}** | Chỉ còn vay được tối đa **{avail:,} Ngân phiếu {COIN_ICON}** (hạn mức {_BANK_MAX_LOAN:,} Ngân phiếu {COIN_ICON})."
            new_loan = cur_loan + amt
            conn.execute(
                "UPDATE bank_accounts SET loan_balance = ?, display_name = ?, updated_at = ? WHERE discord_id = ?",
                (new_loan, (display_name or uid)[:80], _now_iso(), uid),
            )
            conn.execute(
                "UPDATE economy_wallets SET balance = balance + ?, updated_at = ? WHERE discord_id = ?",
                (amt, _now_iso(), uid),
            )
            w_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_wallet = int(w_row["balance"]) if w_row else 0
    return True, (
        f"💳 **{display_name or uid}** đã vay **+{amt:,} Ngân phiếu {COIN_ICON}** (lãi **+{int(_BANK_LOAN_RATE*100)}%/ngày**)!\n"
        f"• Dư nợ mới: **{new_loan:,}/{_BANK_MAX_LOAN:,} Ngân phiếu {COIN_ICON}** | Ví hiện tại: **{new_wallet:,} Ngân phiếu {COIN_ICON}**"
    )


def bank_repay(discord_id: str, display_name: str, amount_raw: str | int) -> tuple[bool, str]:
    uid = str(discord_id)
    get_or_create_wallet(uid, display_name)
    with _DB_LOCK:
        with _connect() as conn:
            acc, _days, _earned, _fee = _sync_bank_interest_locked(conn, uid)
            if acc is None:
                return False, "🏦 Bạn chưa mở tài khoản ngân hàng! Gõ `smotk` hoặc `/mo_tk` trước nhé."
            cur_loan = int(acc["loan_balance"])
            if cur_loan <= 0:
                return False, "✅ Bạn hiện không có khoản nợ ngân hàng nào!"
            if isinstance(amount_raw, str) and amount_raw.strip().lower() in ("all", "tatca", "het", "hết"):
                bal_r = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                amt = min(cur_loan, int(bal_r["balance"]) if bal_r else 0)
            else:
                try:
                    amt = int(amount_raw)
                except (TypeError, ValueError):
                    return False, "⚠️ Số tiền trả không hợp lệ. Cú pháp: `strano <số|all>`."
                amt = min(amt, cur_loan)
            if amt <= 0:
                return False, "⚠️ Số Ngân phiếu trả nợ phải lớn hơn 0 (hoặc ví bạn không đủ Ngân phiếu)."
            cur = conn.execute(
                "UPDATE economy_wallets SET balance = balance - ?, updated_at = ? WHERE discord_id = ? AND balance >= ?",
                (amt, _now_iso(), uid, amt),
            )
            if cur.rowcount != 1:
                row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                cur_bal = int(row["balance"]) if row else 0
                return False, f"⚠️ Ví bạn chỉ còn **{cur_bal:,} Ngân phiếu {COIN_ICON}**, không đủ để trả **{amt:,} Ngân phiếu {COIN_ICON}**."
            new_loan = cur_loan - amt
            conn.execute(
                "UPDATE bank_accounts SET loan_balance = ?, updated_at = ? WHERE discord_id = ?",
                (new_loan, _now_iso(), uid),
            )
            w_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_wallet = int(w_row["balance"]) if w_row else 0
    return True, f"✅ **{display_name or uid}** đã trả nợ **-{amt:,} Ngân phiếu {COIN_ICON}**! Dư nợ còn lại: **{new_loan:,} Ngân phiếu {COIN_ICON}** | Ví còn: **{new_wallet:,} Ngân phiếu {COIN_ICON}**."


def get_economy_leaderboard(limit: int = 10) -> list[dict[str, Any]]:
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT discord_id, display_name, balance, streak FROM economy_wallets ORDER BY balance DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [dict(r) for r in rows]
