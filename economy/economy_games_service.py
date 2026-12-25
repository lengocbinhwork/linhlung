"""Mini-games, Lì xì, Danh hiệu & BXH mở rộng tách từ economy/economy_plus.py."""
from __future__ import annotations

import asyncio
import random
import time
from typing import Any
from shared.errors import JSON_ERRORS

import economy.economy_plus as ep
from services.db_core import _DB_LOCK, _connect
from economy.community_bank import get_economy_leaderboard

try:
    import discord
except ImportError:  # pragma: no cover
    discord = None  # type: ignore[assignment]



def _ensure_wallet_locked(*a, **kw): return ep._ensure_wallet_locked(*a, **kw)
def _try_cooldown_locked(*a, **kw): return ep._try_cooldown_locked(*a, **kw)
def _record_tx_locked(*a, **kw): return ep._record_tx_locked(*a, **kw)
def _fmt_wait(*a, **kw): return ep._fmt_wait(*a, **kw)
def _now_iso(*a, **kw): return ep._now_iso(*a, **kw)
def _gen_short_id(*a, **kw): return ep._gen_short_id(*a, **kw)
def normalize_currency(*a, **kw): return ep.normalize_currency(*a, **kw)
def parse_amount_token(*a, **kw): return ep.parse_amount_token(*a, **kw)
import json
BAUCUA_ALIASES = ep.BAUCUA_ALIASES
TITLES_CATALOG = ep.TITLES_CATALOG
def _seed_and_drift_stocks_locked(*a, **kw): return ep._seed_and_drift_stocks_locked(*a, **kw)
COIN_ICON = ep.COIN_ICON
KCT_ICON = ep.KCT_ICON
ORBS_ICON = ep.ORBS_ICON
TICKET_ICON = ep.TICKET_ICON
CURRENCY_META = ep.CURRENCY_META
BAUCUA_ITEMS = ep.BAUCUA_ITEMS
RUBY_ICON = ep.RUBY_ICON
_GUESS_COOLDOWN_SEC = ep._GUESS_COOLDOWN_SEC
_MAX_BET_DEFAULT = ep._MAX_BET_DEFAULT
add_currency = ep.add_currency
atomic_spend_currency = ep.atomic_spend_currency

def _bind_ep():
    return (
        ep._ensure_wallet_locked,
        ep._try_cooldown_locked,
        ep._record_tx_locked,
        ep._fmt_wait,
        ep._now_iso,
        ep._gen_short_id,
        ep.COIN_ICON,
        ep.KCT_ICON,
        ep.ORBS_ICON,
        ep.TICKET_ICON,
        ep.normalize_currency,
        ep.parse_amount_token,
    )


def play_baucua(discord_id: str, display_name: str, pick_raw: str, amount: int) -> tuple[bool, str]:
    pick = BAUCUA_ALIASES.get((pick_raw or "").strip().lower())
    if not pick:
        return False, "Chọn cửa hợp lệ: `bau`, `cua`, `tom`, `ca`, `ga`, `nai`."
    bet = min(_MAX_BET_DEFAULT, int(amount))
    if bet <= 0:
        return False, "Số Ngân phiếu cược phải lớn hơn 0."
    ok, bal_after = atomic_spend_currency(discord_id, display_name, "nganphieu", bet)
    if not ok:
        return False, f"Ví bạn không đủ **{bet:,} Ngân phiếu** (hiện có **{bal_after:,} Ngân phiếu**)."
    rolls = random.choices(list(BAUCUA_ITEMS.keys()), k=3)
    matches = rolls.count(pick)
    r_str = " | ".join(f"{BAUCUA_ITEMS[x][0]} {BAUCUA_ITEMS[x][1]}" for x in rolls)
    p_em, p_lbl = BAUCUA_ITEMS[pick]
    if matches > 0:
        payout = bet * (matches + 1)
        new_bal = add_currency(discord_id, display_name, "nganphieu", payout)
        with _DB_LOCK:
            with _connect() as conn:
                _record_tx_locked(conn, str(discord_id), "baucua_win", payout - bet, new_bal, f"Bầu cua trúng x{matches+1} ({pick})")
        return True, f"🎲 **BẦU CUA:** {r_str}\n🎉 Cửa {p_em} **{p_lbl}** về **{matches} lần**! Bạn thắng **+{payout - bet:,} Ngân phiếu** (nhận {payout:,} Ngân phiếu). Ví: **{new_bal:,} Ngân phiếu**"
    with _DB_LOCK:
        with _connect() as conn:
            _record_tx_locked(conn, str(discord_id), "baucua_lose", -bet, bal_after, f"Bầu cua thua ({pick})")
    return True, f"🎲 **BẦU CUA:** {r_str}\n💨 Cửa {p_em} **{p_lbl}** không về. Bạn mất **-{bet:,} Ngân phiếu**. Ví: **{bal_after:,} Ngân phiếu**"


def play_coinflip(discord_id: str, display_name: str, side_raw: str, amount: int) -> tuple[bool, str]:
    tok = (side_raw or "").strip().lower()
    if tok in ("h", "head", "heads", "ngua", "ngửa", "n"):
        pick = "h"
    elif tok in ("t", "tail", "tails", "sap", "sấp", "s"):
        pick = "t"
    else:
        return False, "Chọn mặt hợp lệ: `h` (ngửa) hoặc `t` (sấp). Ví dụ: `scf h 100`."
    bet = min(_MAX_BET_DEFAULT, int(amount))
    if bet <= 0:
        return False, "Số Ngân phiếu cược phải lớn hơn 0."
    ok, bal_after = atomic_spend_currency(discord_id, display_name, "nganphieu", bet)
    if not ok:
        return False, f"Ví bạn không đủ **{bet:,} Ngân phiếu** (hiện có **{bal_after:,} Ngân phiếu**)."
    res = random.choice(["h", "t"])
    lbl = "Ngửa (H)" if res == "h" else "Sấp (T)"
    if res == pick:
        payout = bet * 2
        new_bal = add_currency(discord_id, display_name, "nganphieu", payout)
        with _DB_LOCK:
            with _connect() as conn:
                _record_tx_locked(conn, str(discord_id), "coinflip_win", bet, new_bal, f"Tung xu thắng ({lbl})")
        return True, f"{COIN_ICON} Đồng xu ra **{lbl}**! 🎉 Bạn thắng **+{bet:,} Ngân phiếu**. Ví: **{new_bal:,} Ngân phiếu**"
    with _DB_LOCK:
        with _connect() as conn:
            _record_tx_locked(conn, str(discord_id), "coinflip_lose", -bet, bal_after, f"Tung xu thua ({lbl})")
    return True, f"{COIN_ICON} Đồng xu ra **{lbl}**! 💨 Bạn thua **-{bet:,} Ngân phiếu**. Ví: **{bal_after:,} Ngân phiếu**"


def play_dice(discord_id: str, display_name: str, face: int, amount: int) -> tuple[bool, str]:
    if face < 1 or face > 6:
        return False, "Chọn mặt xúc xắc từ **1 đến 6**. Ví dụ: `sdice 6 100`."
    bet = min(_MAX_BET_DEFAULT, int(amount))
    if bet <= 0:
        return False, "Số Ngân phiếu cược phải lớn hơn 0."
    ok, bal_after = atomic_spend_currency(discord_id, display_name, "nganphieu", bet)
    if not ok:
        return False, f"Ví bạn không đủ **{bet:,} Ngân phiếu** (hiện có **{bal_after:,} Ngân phiếu**)."
    rolled = random.randint(1, 6)
    if rolled == face:
        payout = bet * 6
        new_bal = add_currency(discord_id, display_name, "nganphieu", payout)
        with _DB_LOCK:
            with _connect() as conn:
                _record_tx_locked(conn, str(discord_id), "dice_win", payout - bet, new_bal, f"Xúc xắc trúng mặt {rolled}")
        return True, f"🎲 Xúc xắc lăn ra **{rolled}**! Trúng đậm **×6**: **+{payout - bet:,} Ngân phiếu** (nhận {payout:,} Ngân phiếu). Ví: **{new_bal:,} Ngân phiếu**"
    with _DB_LOCK:
        with _connect() as conn:
            _record_tx_locked(conn, str(discord_id), "dice_lose", -bet, bal_after, f"Xúc xắc trượt ({face} vs {rolled})")
    return True, f"🎲 Xúc xắc lăn ra **{rolled}** (bạn chọn {face}). Mất **-{bet:,} Ngân phiếu**. Ví: **{bal_after:,} Ngân phiếu**"


def play_hilo(discord_id: str, display_name: str, pick_raw: str, amount: int) -> tuple[bool, str]:
    tok = (pick_raw or "").strip().lower()
    if tok in ("cao", "high", "hi", "h", "lon", "lớn"):
        pick = "cao"
    elif tok in ("thap", "thấp", "low", "lo", "l", "nho", "nhỏ"):
        pick = "thap"
    else:
        return False, "Chọn `cao` hoặc `thap`. Ví dụ: `sct cao 100`."
    bet = min(_MAX_BET_DEFAULT, int(amount))
    if bet <= 0:
        return False, "Số Ngân phiếu cược phải lớn hơn 0."
    ok, bal_after = atomic_spend_currency(discord_id, display_name, "nganphieu", bet)
    if not ok:
        return False, f"Ví bạn không đủ **{bet:,} Ngân phiếu** (hiện có **{bal_after:,} Ngân phiếu**)."
    base = random.randint(20, 80)
    nxt = random.randint(1, 100)
    won = (pick == "cao" and nxt > base) or (pick == "thap" and nxt < base)
    if nxt == base:
        new_bal = add_currency(discord_id, display_name, "nganphieu", bet)
        return True, f"🃏 Số mốc **{base}** → rút ra **{nxt}** (Hòa!). Hoàn lại **{bet:,} Ngân phiếu**. Ví: **{new_bal:,} Ngân phiếu**"
    if won:
        payout = bet * 2
        new_bal = add_currency(discord_id, display_name, "nganphieu", payout)
        with _DB_LOCK:
            with _connect() as conn:
                _record_tx_locked(conn, str(discord_id), "hilo_win", bet, new_bal, f"Cao thấp thắng ({base}->{nxt})")
        return True, f"🃏 Số mốc **{base}** → rút ra **{nxt}**! 🎉 Bạn thắng **+{bet:,} Ngân phiếu**. Ví: **{new_bal:,} Ngân phiếu**"
    with _DB_LOCK:
        with _connect() as conn:
            _record_tx_locked(conn, str(discord_id), "hilo_lose", -bet, bal_after, f"Cao thấp thua ({base}->{nxt})")
    return True, f"🃏 Số mốc **{base}** → rút ra **{nxt}**! 💨 Bạn thua **-{bet:,} Ngân phiếu**. Ví: **{bal_after:,} Ngân phiếu**"


def play_lucky_wheel(discord_id: str, display_name: str, mode: str = "nganphieu") -> tuple[bool, str]:
    m = (mode or "nganphieu").strip().lower()
    if m in ("orb", "vanngockhoa"):
        ok, rem = atomic_spend_currency(discord_id, display_name, "vanngockhoa", 10)
        if not ok:
            return False, f"🔮 **Vòng Quay Văn ngọc khóa** cần **10 {ORBS_ICON} Văn ngọc khóa** (bạn đang có **{rem}** Văn ngọc khóa)."
        roll = random.random()
        if roll < 0.03:
            add_currency(discord_id, display_name, "vanngocmay", 1)
            return True, f"{ORBS_ICON} **VÒNG QUAY VĂN NGỌC KHÓA** (-10 Văn ngọc khóa): ✨ **JACKPOT!** Trúng **+1 {RUBY_ICON} Văn ngọc mây**!"
        if roll < 0.18:
            add_currency(discord_id, display_name, "vanngocnap", 3)
            return True, f"{ORBS_ICON} **VÒNG QUAY VĂN NGỌC KHÓA** (-10 Văn ngọc khóa): Trúng **+3 {KCT_ICON} Văn ngọc nạp**!"
        if roll < 0.45:
            add_currency(discord_id, display_name, "xu", 2)
            return True, f"{ORBS_ICON} **VÒNG QUAY VĂN NGỌC KHÓA** (-10 Văn ngọc khóa): Trúng **+2 {TICKET_ICON} Xu**!"
        xu = random.randint(400, 1800)
        bal = add_currency(discord_id, display_name, "nganphieu", xu)
        return True, f"{ORBS_ICON} **VÒNG QUAY VĂN NGỌC KHÓA** (-10 Văn ngọc khóa): Trúng **+{xu:,} {COIN_ICON} Ngân phiếu**! Ví: **{bal:,} Ngân phiếu**"

    # Default: Ngân phiếu wheel (500 Ngân phiếu)
    ok, rem = atomic_spend_currency(discord_id, display_name, "nganphieu", 500)
    if not ok:
        return False, f"🎡 **Vòng Quay May Mắn** cần **500 {COIN_ICON} Ngân phiếu** (bạn đang có **{rem:,}** Ngân phiếu)."
    roll = random.random()
    if roll < 0.06:
        add_currency(discord_id, display_name, "vanngocnap", 2)
        return True, f"🎡 **VÒNG QUAY NGÂN PHIẾU** (-500 Ngân phiếu): Trúng **+2 {KCT_ICON} Văn ngọc nạp**!"
    if roll < 0.22:
        add_currency(discord_id, display_name, "vanngockhoa", 8)
        return True, f"🎡 **VÒNG QUAY NGÂN PHIẾU** (-500 Ngân phiếu): Trúng **+8 {ORBS_ICON} Văn ngọc khóa**!"
    if roll < 0.42:
        add_currency(discord_id, display_name, "xu", 1)
        return True, f"🎡 **VÒNG QUAY NGÂN PHIẾU** (-500 Ngân phiếu): Trúng **+1 {TICKET_ICON} Xu**!"
    if roll < 0.80:
        xu = random.choice([250, 500, 750, 1000, 1500])
        bal = add_currency(discord_id, display_name, "nganphieu", xu)
        return True, f"🎡 **VÒNG QUAY NGÂN PHIẾU** (-500 Ngân phiếu): Trúng **+{xu:,} {COIN_ICON} Ngân phiếu**! Ví: **{bal:,} Ngân phiếu**"
    return True, f"🎡 **VÒNG QUAY NGÂN PHIẾU** (-500 Ngân phiếu): Ôi trượt rồi, chúc may mắn lần sau! Ví: **{rem:,} Ngân phiếu**"


def play_guess_number(discord_id: str, display_name: str, guess: int) -> tuple[bool, str]:
    if guess < 1 or guess > 20:
        return False, "Đoán một số từ **1 đến 20**. Ví dụ: `sdoanso 7`."
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            wait = _try_cooldown_locked(conn, uid, "guess", _GUESS_COOLDOWN_SEC)
            if wait > 0:
                return False, f"⏳ Bạn vừa đoán số xong, thử lại sau **{_fmt_wait(wait)}**."
    target = random.randint(1, 20)
    if guess == target:
        bal = add_currency(uid, display_name, "nganphieu", 500)
        add_currency(uid, display_name, "vanngockhoa", 3)
        return True, f"🎯 **CHÍNH XÁC!** Số bí ẩn là **{target}**! Thưởng **+500 {COIN_ICON} Ngân phiếu** và **+3 {ORBS_ICON} Văn ngọc khóa**. Ví: **{bal:,} Ngân phiếu**"
    return True, f"🔢 Số bí ẩn là **{target}** (bạn đoán {guess}). Chưa trúng — thử lại sau 3 phút nhé!"


# ==============================================================================
# 6. LÌ XÌ KÊNH (slixi / snhanlixi)
# ==============================================================================
def create_red_envelope(creator_id: str, creator_name: str, total_amount: int, slots: int = 5) -> tuple[bool, str, str]:
    amt = int(total_amount)
    n_slots = max(2, min(20, int(slots)))
    if amt < n_slots * 10:
        return False, f"Số Ngân phiếu lì xì tối thiểu cho {n_slots} suất là **{n_slots * 10:,} Ngân phiếu**.", ""
    uid = str(creator_id)
    now_iso = _now_iso()
    with _DB_LOCK:
        with _connect() as conn:
            _ensure_wallet_locked(conn, uid, creator_name)
            cur = conn.execute(
                "UPDATE economy_wallets SET balance = balance - ?, updated_at = ? WHERE discord_id = ? AND balance >= ?",
                (amt, now_iso, uid, amt),
            )
            if cur.rowcount != 1:
                row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                have = int(row["balance"]) if row else 0
                return False, f"Bạn không đủ **{amt:,} Ngân phiếu** để phát lì xì (hiện có **{have:,} Ngân phiếu**).", ""
            bal_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            bal_after = int(bal_row["balance"]) if bal_row else 0
            eid = _gen_short_id("lx", 6)
            conn.execute(
                "INSERT INTO red_envelopes (envelope_id, creator_id, creator_name, total_amount, remaining_amount, remaining_slots, claims_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, '{}', ?)",
                (eid, uid, creator_name[:80], amt, amt, n_slots, now_iso),
            )
            _record_tx_locked(conn, uid, "lixi_send", -amt, bal_after, f"Phát lì xì {eid} ({n_slots} suất)")
    msg = (
        f"🧧 **{creator_name}** vừa tung phong bao lì xì **{amt:,} {COIN_ICON} Ngân phiếu** ({n_slots} suất)!\n"
        f"• Bấm nút bên dưới hoặc gõ `snhanlixi {eid}` để nhận lộc!"
    )
    return True, msg, eid


def claim_red_envelope(envelope_id: str, user_id: str, user_name: str) -> tuple[bool, str]:
    eid = (envelope_id or "").strip().lower()
    uid = str(user_id)
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute("SELECT * FROM red_envelopes WHERE envelope_id = ?", (eid,)).fetchone()
            if not row:
                return False, f"Không tìm thấy bao lì xì `{eid}`."
            rem_slots = int(row["remaining_slots"])
            rem_amt = int(row["remaining_amount"])
            if rem_slots <= 0 or rem_amt <= 0:
                return False, "Bao lì xì này đã được nhận hết rồi!"
            try:
                claims = json.loads(row["claims_json"] or "{}")
            except (ValueError, TypeError):
                claims = {}
            if uid in claims:
                return False, f"Bạn đã nhận lì xì này rồi (**+{claims[uid]:,} Ngân phiếu**)."
            if rem_slots == 1:
                got = rem_amt
            else:
                max_share = max(10, rem_amt - (rem_slots - 1) * 10)
                avg = rem_amt // rem_slots
                got = random.randint(max(10, avg // 2), min(max_share, max(10, avg * 2)))
            claims[uid] = got
            new_rem_amt = rem_amt - got
            new_rem_slots = rem_slots - 1
            conn.execute(
                "UPDATE red_envelopes SET remaining_amount = ?, remaining_slots = ?, claims_json = ? WHERE envelope_id = ?",
                (new_rem_amt, new_rem_slots, json.dumps(claims), eid),
            )
            _ensure_wallet_locked(conn, uid, user_name)
            conn.execute(
                "UPDATE economy_wallets SET balance = balance + ?, updated_at = ? WHERE discord_id = ?",
                (got, _now_iso(), uid),
            )
            bal_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_bal = int(bal_row["balance"]) if bal_row else got
            _record_tx_locked(conn, uid, "lixi_claim", got, new_bal, f"Nhận lì xì {eid}")
    return True, f"🧧 **{user_name}** đã bốc được **+{got:,} {COIN_ICON} Ngân phiếu** từ lì xì của **{row['creator_name']}**! (Còn {new_rem_slots} suất)"


# ==============================================================================
# 7. DANH HIỆU, TỈNH/THÀNH & BẢNG XẾP HẠNG MỞ RỘNG
# ==============================================================================
def handle_title_command(discord_id: str, display_name: str, args: list[str]) -> tuple[bool, str]:
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            _ensure_wallet_locked(conn, uid, display_name)
            unlocked = {
                str(r["title_id"])
                for r in conn.execute("SELECT title_id FROM user_titles WHERE discord_id = ?", (uid,)).fetchall()
            }
            unlocked.add("tanthu")
            cur_row = conn.execute("SELECT title FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            current_t = str(cur_row["title"] or "") if cur_row else ""

    if not args:
        lines = ["🏅 **DANH HIỆU (dùng `sdh <mã>` để mua/trang bị):**"]
        for tid, info in TITLES_CATALOG.items():
            meta = CURRENCY_META[info["currency"]]
            status = "✅ Đang đeo" if current_t == tid else ("🔓 Đã sở hữu" if tid in unlocked else f"💰 {info['cost']:,} {meta['emoji']} {meta['label']}")
            lines.append(f"• `{tid}` — **{info['name']}** | {status} — *{info['desc']}*")
        return True, "\n".join(lines)

    tid = args[0].strip().lower()
    if tid in ("off", "none", "tat", "go"):
        with _DB_LOCK:
            with _connect() as conn:
                conn.execute("UPDATE economy_wallets SET title = '', updated_at = ? WHERE discord_id = ?", (_now_iso(), uid))
        return True, "🏅 Đã gỡ danh hiệu hiện tại."

    if tid not in TITLES_CATALOG:
        return False, f"Không tìm thấy danh hiệu `{tid}`. Gõ `sdh` để xem danh sách."

    info = TITLES_CATALOG[tid]
    if tid not in unlocked:
        ok, have = atomic_spend_currency(uid, display_name, info["currency"], info["cost"])
        if not ok:
            meta = CURRENCY_META[info["currency"]]
            return False, f"Bạn cần **{info['cost']:,} {meta['emoji']} {meta['label']}** để mở danh hiệu **{info['name']}** (hiện có **{have:,}**)."
        with _DB_LOCK:
            with _connect() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO user_titles (discord_id, title_id, unlocked_at) VALUES (?, ?, ?)",
                    (uid, tid, _now_iso()),
                )

    with _DB_LOCK:
        with _connect() as conn:
            conn.execute("UPDATE economy_wallets SET title = ?, updated_at = ? WHERE discord_id = ?", (tid, _now_iso(), uid))
    return True, f"🏅 Đã trang bị danh hiệu **{info['name']}**!"


def set_province(discord_id: str, display_name: str, province_text: str) -> tuple[bool, str]:
    prov = (province_text or "").strip()[:40]
    if not prov:
        return False, "Cú pháp: `sprovince <tên tỉnh/thành>` (ví dụ: `sprovince Bắc Ninh`)."
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            _ensure_wallet_locked(conn, uid, display_name)
            conn.execute("UPDATE economy_wallets SET province = ?, updated_at = ? WHERE discord_id = ?", (prov, _now_iso(), uid))
    return True, f"📍 Đã cập nhật tỉnh/thành đại diện: **{prov}**."


def get_extended_leaderboard(board: str, limit: int = 10) -> tuple[str, list[tuple[str, str]]]:
    lim = max(1, min(20, int(limit)))
    with _DB_LOCK:
        with _connect() as conn:
            if board == "vanngocnap":
                rows = conn.execute(
                    "SELECT display_name, kct AS val FROM economy_wallets WHERE kct > 0 ORDER BY kct DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return f"{KCT_ICON} **BXH Văn ngọc nạp (Văn ngọc nạp):**", [(str(r["display_name"]), f"**{int(r['val']):,} Văn ngọc nạp**") for r in rows]
            if board == "vanngockhoa":
                rows = conn.execute(
                    "SELECT display_name, orbs AS val FROM economy_wallets WHERE orbs > 0 ORDER BY orbs DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return f"{ORBS_ICON} **BXH Văn ngọc khóa:**", [(str(r["display_name"]), f"**{int(r['val']):,} Văn ngọc khóa**") for r in rows]
            if board == "vanngocmay":
                rows = conn.execute(
                    "SELECT display_name, rubies AS val FROM economy_wallets WHERE rubies > 0 ORDER BY rubies DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return f"{RUBY_ICON} **BXH Văn ngọc mây:**", [(str(r["display_name"]), f"**{int(r['val']):,} Văn ngọc mây**") for r in rows]
            if board == "cp":
                stocks = {s["symbol"]: int(s["price"]) for s in _seed_and_drift_stocks_locked(conn)}
                rows = conn.execute("SELECT discord_id, symbol, qty FROM stock_holdings WHERE qty > 0").fetchall()
                totals: dict[str, int] = {}
                for r in rows:
                    uid = str(r["discord_id"])
                    totals[uid] = totals.get(uid, 0) + int(r["qty"]) * stocks.get(str(r["symbol"]), 0)
                top = sorted(totals.items(), key=lambda x: x[1], reverse=True)[:lim]
                out = []
                for uid, val in top:
                    nr = conn.execute("SELECT display_name FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                    out.append((str(nr["display_name"]) if nr else uid, f"**{val:,} Ngân phiếu**"))
                return "📈 **BXH Cổ Đông (Giá trị Cổ Phiếu):**", out
    return "🏆 **BXH:**", []


# ==============================================================================
# 8. NÚT LÌ XÌ & BỘ XỬ LÝ LỆNH TIỀN TỐ (KHÔNG DÙNG DẤU _)
# ==============================================================================
if discord is not None and hasattr(discord, "ui") and hasattr(discord.ui, "Button"):
    class RedEnvelopeView(discord.ui.View):
        def __init__(self, envelope_id: str):
            super().__init__(timeout=600)
            self.envelope_id = envelope_id

            btn = discord.ui.Button(label="Nhận Lì Xì", emoji="🧧", style=discord.ButtonStyle.danger)
            btn.callback = self._on_claim
            self.add_item(btn)

        async def _on_claim(self, interaction: discord.Interaction):
            u = interaction.user
            uname = getattr(u, "display_name", None) or u.name
            ok, msg = await asyncio.to_thread(claim_red_envelope, self.envelope_id, str(u.id), uname)
            if ok:
                await interaction.response.send_message(msg)
            else:
                await interaction.response.send_message(f"⚠️ {msg}", ephemeral=True)
