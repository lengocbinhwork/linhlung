"""
economy_plus.py — Mở rộng hệ thống kinh tế & minigame kiểu MingSengBot cho Linh Lung Bot.

Bao gồm:
1. Đa tiền tệ (Xu, Vé/Ticket, Kim Cương Tím/KCT, Orbs, Ngọc Hồng/Ruby) & quy đổi vé.
2. Việc làm công ty (SUSI, VAPH, NEXT, ECOS, MEDX, LOGX, WOOD) & thăng tiến.
3. Thị trường cổ phiếu ảo & danh mục đầu tư.
4. Minigame mới: Bầu cua (sbc), Tung đồng xu (scf), Xúc xắc (sdice), Cao thấp (sct),
   Vòng quay Xu/Orbs (svq), Đoán số bí ẩn (sdoanso), Lì xì kênh (slixi / snhanlixi).
5. Danh hiệu (sdanhhieu / sdh), tỉnh/thành đại diện (sprovince) & BXH mở rộng.

Quy ước lệnh tiền tố: CHỈ dùng `s`/`S`, KHÔNG có dấu gạch dưới `_` trong tên lệnh/alias.
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import string
import time
from datetime import datetime, timedelta, timezone
from typing import Any

try:
    import discord
except ImportError:  # pragma: no cover
    discord = None  # type: ignore[assignment]

from services.db_core import _DB_LOCK, _connect

_VN_TZ = timezone(timedelta(hours=7))

# ==============================================================================
# 1. CẤU HÌNH ĐA TIỀN TỆ, CÔNG TY, CỔ PHIẾU & DANH HIỆU
# ==============================================================================
COIN_ICON = os.getenv("COIN_ICON", "🪙").strip() or "🪙"
TICKET_ICON = os.getenv("TICKET_ICON", "🎫").strip() or "🎫"
KCT_ICON = os.getenv("KCT_ICON", "💎").strip() or "💎"
ORBS_ICON = os.getenv("ORBS_ICON", "🔷").strip() or "🔷"
RUBY_ICON = os.getenv("RUBY_ICON", "♦️").strip() or "♦️"
FISH_ICON = os.getenv("FISH_ICON", "🐟").strip() or "🐟"

CURRENCY_META: dict[str, dict[str, Any]] = {
    "xu": {"col": "balance", "label": "Xu", "emoji": COIN_ICON, "aliases": ("xu", "coin", "coins", "gold", "tien")},
    "ticket": {"col": "tickets", "label": "Vé", "emoji": TICKET_ICON, "aliases": ("ticket", "tickets", "ve", "vé")},
    "kct": {"col": "kct", "label": "Kim Cương Tím", "emoji": KCT_ICON, "aliases": ("kct", "kimcuong", "kimcuongtim", "gem")},
    "orbs": {"col": "orbs", "label": "Orbs", "emoji": ORBS_ICON, "aliases": ("orb", "orbs", "ngocxanh")},
    "ruby": {"col": "rubies", "label": "Ngọc Hồng", "emoji": RUBY_ICON, "aliases": ("ruby", "rubies", "ngochong", "hongngoc")},
}

COMPANIES: dict[str, dict[str, Any]] = {
    "SUSI": {"name": "SUSI Seafood", "sector": "Thủy sản", "base_salary": 220, "base_price": 120},
    "VAPH": {"name": "VAPH Mining", "sector": "Khoáng sản", "base_salary": 240, "base_price": 150},
    "NEXT": {"name": "NEXT Tech", "sector": "Công nghệ", "base_salary": 260, "base_price": 210},
    "ECOS": {"name": "ECOS Green", "sector": "Năng lượng", "base_salary": 230, "base_price": 135},
    "MEDX": {"name": "MEDX Pharma", "sector": "Dược phẩm", "base_salary": 250, "base_price": 185},
    "LOGX": {"name": "LOGX Express", "sector": "Vận tải", "base_salary": 210, "base_price": 105},
    "WOOD": {"name": "WOOD Timber", "sector": "Lâm nghiệp", "base_salary": 200, "base_price": 95},
}

JOB_POSITIONS: list[tuple[str, int, int]] = [
    # (Tên chức danh, XP cần để đạt bậc này, hệ số lương %)
    ("Thực Tập Sinh", 0, 100),
    ("Nhân Viên Chính Thức", 50, 125),
    ("Chuyên Viên", 150, 155),
    ("Trưởng Nhóm", 320, 195),
    ("Giám Đốc Bộ Phận", 600, 250),
]

TITLES_CATALOG: dict[str, dict[str, Any]] = {
    "tanthu": {"name": "Tân Thủ Linh Lung", "currency": "xu", "cost": 0, "desc": "Danh hiệu khởi đầu miễn phí"},
    "canthu": {"name": "Đệ Nhất Cần Thủ", "currency": "xu", "cost": 5000, "desc": "Người yêu sông nước"},
    "thomo": {"name": "Chúa Tể Hầm Mỏ", "currency": "xu", "cost": 6000, "desc": "Chuyên gia đào quặng"},
    "cophieu": {"name": "Cá Mập Chứng Khoán", "currency": "kct", "cost": 15, "desc": "Nhà đầu tư lão luyện"},
    "daigia": {"name": "Đại Gia Trà Quán", "currency": "kct", "cost": 30, "desc": "Phú hộ nổi danh khắp bang"},
    "bavuong": {"name": "Bá Vương Giải Trí", "currency": "ruby", "cost": 2, "desc": "Danh hiệu huyền thoại bằng Ngọc Hồng"},
}

BAUCUA_ITEMS: dict[str, tuple[str, str]] = {
    "bau": ("🍐", "Bầu"),
    "cua": ("🦀", "Cua"),
    "tom": ("🦐", "Tôm"),
    "ca": ("🐟", "Cá"),
    "ga": ("🐓", "Gà"),
    "nai": ("🦌", "Nai"),
}
BAUCUA_ALIASES: dict[str, str] = {
    "bau": "bau", "bầu": "bau",
    "cua": "cua",
    "tom": "tom", "tôm": "tom",
    "ca": "ca", "cá": "ca",
    "ga": "ga", "gà": "ga",
    "nai": "nai",
}

_WORK_COOLDOWN_SEC = 60.0
_WORK_COOLDOWN_BY_COMPANY: dict[str, float] = {}
_GUESS_COOLDOWN_SEC = 180.0
_STOCK_DRIFT_INTERVAL_SEC = 1800.0
_MAX_BET_DEFAULT = 500_000


def _now_iso() -> str:
    return datetime.now(_VN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _fmt_wait(sec: float) -> str:
    s = max(1, int(sec + 0.999))
    m, r = divmod(s, 60)
    if m > 0:
        return f"{m}p {r}s" if r else f"{m}p"
    return f"{r}s"


def _gen_short_id(prefix: str = "", length: int = 6) -> str:
    chars = string.ascii_lowercase + string.digits
    return prefix + "".join(random.choices(chars, k=length))


def normalize_currency(raw: str) -> str | None:
    tok = (raw or "").strip().lower()
    for key, meta in CURRENCY_META.items():
        if tok == key or tok in meta["aliases"]:
            return key
    return None


def parse_amount_token(raw: str, max_val: int | None = None) -> int | None:
    s = str(raw or "").strip().lower().replace(",", "").replace("_", "")
    if not s:
        return None
    mult = 1
    if s.endswith("k"):
        mult = 1_000
        s = s[:-1]
    elif s.endswith("m"):
        mult = 1_000_000
        s = s[:-1]
    try:
        val = int(round(float(s) * mult))
    except ValueError:
        return None
    if val <= 0:
        return None
    if max_val is not None:
        return min(val, max_val)
    return val


# ==============================================================================
# 2. ĐA TIỀN TỆ & HỒ SƠ MỞ RỘNG
# ==============================================================================
def _ensure_wallet_locked(conn, uid: str, display_name: str = "") -> None:
    row = conn.execute("SELECT discord_id FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
    if not row:
        conn.execute(
            "INSERT INTO economy_wallets (discord_id, display_name, balance, last_daily_date, streak, updated_at, tickets, kct, orbs, rubies, title, province) "
            "VALUES (?, ?, 100, '', 0, ?, 0, 0, 0, 0, '', '')",
            (uid, (display_name or uid)[:80], _now_iso()),
        )
    elif display_name:
        conn.execute(
            "UPDATE economy_wallets SET display_name = ?, updated_at = ? WHERE discord_id = ?",
            (display_name[:80], _now_iso(), uid),
        )


def _try_cooldown_locked(conn, uid: str, action: str, duration_sec: float) -> float:
    now_t = time.time()
    row = conn.execute(
        "SELECT ready_ts FROM game_cooldowns WHERE discord_id = ? AND action = ?",
        (uid, action),
    ).fetchone()
    if row and float(row["ready_ts"]) > now_t:
        return float(row["ready_ts"]) - now_t
    conn.execute(
        "INSERT INTO game_cooldowns (discord_id, action, ready_ts) VALUES (?, ?, ?) "
        "ON CONFLICT(discord_id, action) DO UPDATE SET ready_ts = excluded.ready_ts",
        (uid, action, now_t + duration_sec),
    )
    return 0.0


def _record_tx_locked(conn, uid: str, tx_type: str, amount: int, bal_after: int, note: str = "") -> None:
    conn.execute(
        "INSERT INTO game_transactions (discord_id, tx_type, amount, balance_after, note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (uid, tx_type[:32], int(amount), int(bal_after), note[:240], _now_iso()),
    )


def get_multi_wallet(discord_id: str, display_name: str = "") -> dict[str, Any]:
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            _ensure_wallet_locked(conn, uid, display_name)
            row = conn.execute("SELECT * FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            st = conn.execute("SELECT fish_count, tickets FROM game_stats WHERE discord_id = ?", (uid,)).fetchone()
            w = dict(row) if row else {}
            tickets = max(int(w.get("tickets", 0) or 0), int(st["tickets"]) if st else 0)
            fish_count = int(st["fish_count"]) if st else 0
            return {
                "discord_id": uid,
                "display_name": str(w.get("display_name") or display_name or uid),
                "xu": int(w.get("balance", 0) or 0),
                "ticket": tickets,
                "kct": int(w.get("kct", 0) or 0),
                "orbs": int(w.get("orbs", 0) or 0),
                "ruby": int(w.get("rubies", 0) or 0),
                "fish": fish_count,
                "streak": int(w.get("streak", 0) or 0),
                "title": str(w.get("title") or ""),
                "province": str(w.get("province") or ""),
            }


def format_multi_wallet(discord_id: str, display_name: str = "") -> str:
    mw = get_multi_wallet(discord_id, display_name)
    title_txt = TITLES_CATALOG.get(mw["title"], {}).get("name", mw["title"]) if mw["title"] else "Không có."
    prov_txt = mw["province"] if mw["province"] else "Chưa đặt (dùng `sprovince <tên>`)"
    return (
        f"💼 **TÀI KHOẢN ĐA TIỀN TỆ — {mw['display_name']}**\n"
        f"• **{mw['xu']:,}** {COIN_ICON} Xu  |  **{mw['ticket']:,}** {TICKET_ICON} Vé  |  **{mw['kct']:,}** {KCT_ICON} KCT\n"
        f"• **{mw['orbs']:,}** {ORBS_ICON} Orbs  |  **{mw['ruby']:,}** {RUBY_ICON} Ngọc Hồng  |  **{mw['fish']:,}** {FISH_ICON} Lượt câu\n"
        f"• Danh hiệu: **{title_txt}**  |  📍 {prov_txt}\n"
        f"• Chuỗi điểm danh: **{mw['streak']} ngày** (đổi vé sang xu bằng `sdve <số>`)"
    )


def add_currency(discord_id: str, display_name: str, currency: str, delta: int) -> int:
    ckey = normalize_currency(currency)
    if not ckey:
        raise ValueError(f"Loại tiền tệ không hợp lệ: {currency!r}")
    col = CURRENCY_META[ckey]["col"]
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            _ensure_wallet_locked(conn, uid, display_name)
            conn.execute(
                f"UPDATE economy_wallets SET {col} = MAX(0, {col} + ?), updated_at = ? WHERE discord_id = ?",
                (int(delta), _now_iso(), uid),
            )
            if ckey == "ticket":
                conn.execute(
                    "INSERT INTO game_stats (discord_id, display_name, tickets, updated_at) VALUES (?, ?, MAX(0, ?), ?) "
                    "ON CONFLICT(discord_id) DO UPDATE SET tickets = MAX(0, tickets + ?)",
                    (uid, (display_name or uid)[:80], int(delta), _now_iso(), int(delta)),
                )
            row = conn.execute(f"SELECT {col} AS v FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            return int(row["v"]) if row else 0


def atomic_spend_currency(discord_id: str, display_name: str, currency: str, amount: int) -> tuple[bool, int]:
    ckey = normalize_currency(currency)
    amt = int(amount)
    if not ckey or amt <= 0:
        return False, 0
    col = CURRENCY_META[ckey]["col"]
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            _ensure_wallet_locked(conn, uid, display_name)
            cur = conn.execute(
                f"UPDATE economy_wallets SET {col} = {col} - ?, updated_at = ? WHERE discord_id = ? AND {col} >= ?",
                (amt, _now_iso(), uid, amt),
            )
            if cur.rowcount != 1:
                row = conn.execute(f"SELECT {col} AS v FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                return False, int(row["v"]) if row else 0
            if ckey == "ticket":
                conn.execute(
                    "UPDATE game_stats SET tickets = MAX(0, tickets - ?), updated_at = ? WHERE discord_id = ?",
                    (amt, _now_iso(), uid),
                )
            row = conn.execute(f"SELECT {col} AS v FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            return True, int(row["v"]) if row else 0


def transfer_currency(
    from_id: str, from_name: str, to_id: str, to_name: str, currency: str, amount: int
) -> tuple[bool, str]:
    ckey = normalize_currency(currency)
    if not ckey:
        return False, "Loại tiền không hợp lệ. Hỗ trợ: `xu`, `ve`, `kct`, `orbs`, `ruby`."
    amt = int(amount)
    if amt <= 0:
        return False, "Số lượng chuyển phải lớn hơn 0."
    if str(from_id) == str(to_id):
        return False, "Không thể tự chuyển cho chính mình."
    meta = CURRENCY_META[ckey]
    col = meta["col"]
    with _DB_LOCK:
        with _connect() as conn:
            _ensure_wallet_locked(conn, str(from_id), from_name)
            _ensure_wallet_locked(conn, str(to_id), to_name)
            cur = conn.execute(
                f"UPDATE economy_wallets SET {col} = {col} - ?, updated_at = ? WHERE discord_id = ? AND {col} >= ?",
                (amt, _now_iso(), str(from_id), amt),
            )
            if cur.rowcount != 1:
                row = conn.execute(f"SELECT {col} AS v FROM economy_wallets WHERE discord_id = ?", (str(from_id),)).fetchone()
                have = int(row["v"]) if row else 0
                return False, f"Bạn chỉ có **{have:,} {meta['emoji']} {meta['label']}**, không đủ để chuyển **{amt:,}**."
            conn.execute(
                f"UPDATE economy_wallets SET {col} = {col} + ?, updated_at = ? WHERE discord_id = ?",
                (amt, _now_iso(), str(to_id)),
            )
            if ckey == "ticket":
                conn.execute("UPDATE game_stats SET tickets = MAX(0, tickets - ?) WHERE discord_id = ?", (amt, str(from_id)))
                conn.execute(
                    "INSERT INTO game_stats (discord_id, display_name, tickets, updated_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(discord_id) DO UPDATE SET tickets = tickets + ?",
                    (str(to_id), (to_name or str(to_id))[:80], amt, _now_iso(), amt),
                )
    return True, f"💸 **{from_name}** đã chuyển **{amt:,} {meta['emoji']} {meta['label']}** cho **{to_name}**!"


def award_daily_bonus_currencies(discord_id: str, display_name: str, streak: int) -> list[str]:
    """Thưởng thêm Vé, Orbs và cơ hội KCT khi điểm danh hằng ngày."""
    uid = str(discord_id)
    orbs_gain = min(8, 3 + streak // 3)
    ticket_gain = 1 if (streak % 7 == 0 or random.random() < 0.15) else 0
    kct_gain = 1 if random.random() < 0.05 else 0

    parts = [f"+{orbs_gain} {ORBS_ICON} Orbs"]
    add_currency(uid, display_name, "orbs", orbs_gain)
    if ticket_gain:
        add_currency(uid, display_name, "ticket", ticket_gain)
        parts.append(f"+{ticket_gain} {TICKET_ICON} Vé")
    if kct_gain:
        add_currency(uid, display_name, "kct", kct_gain)
        parts.append(f"+{kct_gain} {KCT_ICON} KCT")
    return parts


def convert_ticket_to_xu(discord_id: str, display_name: str, qty: int = 1) -> tuple[bool, str]:
    n = max(1, min(100, int(qty)))
    ok, rem_tickets = atomic_spend_currency(discord_id, display_name, "ticket", n)
    if not ok:
        return False, f"Bạn không đủ **{n} {TICKET_ICON} Vé** để quy đổi (hiện có **{rem_tickets}** Vé)."
    total_xu = sum(random.randint(100, 1000) for _ in range(n))
    new_bal = add_currency(discord_id, display_name, "xu", total_xu)
    with _DB_LOCK:
        with _connect() as conn:
            _record_tx_locked(conn, str(discord_id), "ticket_to_xu", total_xu, new_bal, f"Đổi {n} Vé -> {total_xu:,} Xu")
    return True, (
        f"{TICKET_ICON} Đã quy đổi **{n} Vé** nhận được **+{total_xu:,} {COIN_ICON} Xu**!\n"
        f"• Số dư mới: **{new_bal:,} Xu** | Còn lại: **{rem_tickets} Vé**"
    )


# ==============================================================================
# 3. HỆ THỐNG VIỆC LÀM CÔNG TY (JOB SIMULATOR)
# ==============================================================================
def get_job_list_text() -> str:
    lines = ["🏢 **DANH SÁCH CÔNG TY TUYỂN DỤNG** (dùng `sxinviec <MÃ>` để ứng tuyển):"]
    for code, info in COMPANIES.items():
        lines.append(f"• `{code}` — **{info['name']}** ({info['sector']}) | Lương cơ bản: **{info['base_salary']} Xu/ca**")
    lines.append("\nLàm ca bằng `swork` / `slamviec` (hồi chiêu 10 phút, thưởng thêm Orbs & XP thăng chức).")
    return "\n".join(lines)


def apply_job(discord_id: str, display_name: str, company_raw: str) -> tuple[bool, str]:
    code = (company_raw or "").strip().upper()
    if code not in COMPANIES:
        return False, f"Không tìm thấy công ty `{code}`. Dùng `sjoblist` để xem mã hợp lệ."
    uid = str(discord_id)
    now_s = _now_iso()
    with _DB_LOCK:
        with _connect() as conn:
            _ensure_wallet_locked(conn, uid, display_name)
            row = conn.execute("SELECT company, position_idx FROM user_jobs WHERE discord_id = ?", (uid,)).fetchone()
            if row and row["company"] == code:
                return False, f"Bạn hiện đang làm tại **{COMPANIES[code]['name']}** rồi!"
            conn.execute(
                "INSERT INTO user_jobs (discord_id, company, position_idx, shifts, xp, updated_at) VALUES (?, ?, 0, 0, 0, ?) "
                "ON CONFLICT(discord_id) DO UPDATE SET company = excluded.company, position_idx = 0, xp = 0, updated_at = excluded.updated_at",
                (uid, code, now_s),
            )
    info = COMPANIES[code]
    return True, f"🎉 **{display_name}** đã gia nhập **{info['name']}** (`{code}`) với vị trí **Thực Tập Sinh**!\nGõ `swork` để bắt đầu ca làm đầu tiên."


def get_job_info_text(discord_id: str, display_name: str = "") -> str:
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute("SELECT * FROM user_jobs WHERE discord_id = ?", (uid,)).fetchone()
    if not row or not row["company"] or row["company"] not in COMPANIES:
        return "💼 Bạn chưa xin việc tại công ty nào. Gõ `sjoblist` để xem danh sách tuyển dụng!"
    code = str(row["company"])
    info = COMPANIES[code]
    pidx = min(len(JOB_POSITIONS) - 1, int(row["position_idx"] or 0))
    pos_name, _, mult = JOB_POSITIONS[pidx]
    xp = int(row["xp"] or 0)
    next_info = (
        f"Lên chức tiếp theo: **{JOB_POSITIONS[pidx + 1][0]}** ({xp}/{JOB_POSITIONS[pidx + 1][1]} XP)"
        if pidx + 1 < len(JOB_POSITIONS)
        else "Đã đạt chức danh cao nhất!"
    )
    est_salary = int(info["base_salary"] * mult / 100)
    return (
        f"💼 **HỒ SƠ CÔNG VIỆC — {display_name or uid}**\n"
        f"• Công ty: **{info['name']}** (`{code}`) — {info['sector']}\n"
        f"• Chức danh: **{pos_name}** (lương ước tính ~**{est_salary} Xu/ca**)\n"
        f"• Tổng số ca đã làm: **{int(row['shifts'] or 0)} ca** | XP: **{xp}**\n"
        f"• {next_info}"
    )


def do_work_shift(discord_id: str, display_name: str = "") -> tuple[bool, str]:
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            _ensure_wallet_locked(conn, uid, display_name)
            row = conn.execute("SELECT * FROM user_jobs WHERE discord_id = ?", (uid,)).fetchone()
            if not row or not row["company"] or row["company"] not in COMPANIES:
                return False, "💼 Bạn chưa có việc làm! Dùng `sjoblist` và `sxinviec <MÃ>` trước nhé."
            code = str(row["company"])
            work_cd = float(_WORK_COOLDOWN_BY_COMPANY.get(code, _WORK_COOLDOWN_SEC))
            wait = _try_cooldown_locked(conn, uid, "work", work_cd)
            if wait > 0:
                return False, f"⏳ Bạn đang nghỉ giữa ca, thử lại sau **{_fmt_wait(wait)}**."
            info = COMPANIES[code]
            pidx = min(len(JOB_POSITIONS) - 1, int(row["position_idx"] or 0))
            pos_name, _, mult = JOB_POSITIONS[pidx]
            salary = int(info["base_salary"] * mult / 100) + random.randint(-15, 65)
            orbs_gain = random.randint(2, 5)
            xp_gain = random.randint(10, 20)
            new_xp = int(row["xp"] or 0) + xp_gain
            new_shifts = int(row["shifts"] or 0) + 1
            new_pidx = pidx
            while new_pidx + 1 < len(JOB_POSITIONS) and new_xp >= JOB_POSITIONS[new_pidx + 1][1]:
                new_pidx += 1

            conn.execute(
                "UPDATE user_jobs SET position_idx = ?, shifts = ?, xp = ?, updated_at = ? WHERE discord_id = ?",
                (new_pidx, new_shifts, new_xp, _now_iso(), uid),
            )
            conn.execute(
                "UPDATE economy_wallets SET balance = balance + ?, orbs = orbs + ?, updated_at = ? WHERE discord_id = ?",
                (salary, orbs_gain, _now_iso(), uid),
            )
            bal_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_bal = int(bal_row["balance"]) if bal_row else salary
            _record_tx_locked(conn, uid, "work", salary, new_bal, f"Lương ca làm tại {code}")

    promo = ""
    if new_pidx > pidx:
        promo = f"\n🎊 **THĂNG CHỨC!** Bạn đã lên làm **{JOB_POSITIONS[new_pidx][0]}**!"
    return True, (
        f"💼 Hoàn thành ca làm tại **{info['name']}** ({pos_name})!\n"
        f"• Lương: **+{salary:,} {COIN_ICON} Xu** | Thưởng: **+{orbs_gain} {ORBS_ICON} Orbs** | **+{xp_gain} XP**\n"
        f"• Ví hiện tại: **{new_bal:,} Xu**{promo}"
    )


# ==============================================================================
# 4. THỊ TRƯỜNG CỔ PHIẾU ẢO (STOCK MARKET)
# ==============================================================================
def _seed_and_drift_stocks_locked(conn) -> list[dict[str, Any]]:
    now_t = time.time()
    rows = conn.execute("SELECT * FROM stock_market ORDER BY symbol ASC").fetchall()
    existing = {str(r["symbol"]): dict(r) for r in rows}
    for sym, info in COMPANIES.items():
        if sym not in existing:
            conn.execute(
                "INSERT INTO stock_market (symbol, name, sector, price, prev_price, updated_ts) VALUES (?, ?, ?, ?, ?, ?)",
                (sym, info["name"], info["sector"], info["base_price"], info["base_price"], now_t),
            )
            existing[sym] = {
                "symbol": sym,
                "name": info["name"],
                "sector": info["sector"],
                "price": info["base_price"],
                "prev_price": info["base_price"],
                "updated_ts": now_t,
            }
        elif now_t - float(existing[sym]["updated_ts"] or 0.0) >= _STOCK_DRIFT_INTERVAL_SEC:
            old_p = int(existing[sym]["price"])
            pct = random.uniform(-0.08, 0.085)
            new_p = max(20, int(round(old_p * (1.0 + pct))))
            conn.execute(
                "UPDATE stock_market SET prev_price = ?, price = ?, updated_ts = ? WHERE symbol = ?",
                (old_p, new_p, now_t, sym),
            )
            existing[sym]["prev_price"] = old_p
            existing[sym]["price"] = new_p
            existing[sym]["updated_ts"] = now_t
    return [existing[s] for s in COMPANIES]


def get_stock_board_text() -> str:
    with _DB_LOCK:
        with _connect() as conn:
            stocks = _seed_and_drift_stocks_locked(conn)
    lines = ["📈 **SÀN CỔ PHIẾU LINH LUNG** (cập nhật giá mỗi 30 phút):"]
    for st in stocks:
        price = int(st["price"])
        prev = int(st["prev_price"]) or price
        diff = price - prev
        pct = (diff / prev * 100.0) if prev else 0.0
        arrow = "🟢 ▲" if diff > 0 else ("🔴 ▼" if diff < 0 else "⚪ ■")
        lines.append(f"• `{st['symbol']}` **{st['name']}** — **{price:,} Xu** ({arrow} {pct:+.1f}%)")
    lines.append("\nLệnh: `smuacp <MÃ> <số_lượng>` | `sbancp <MÃ> <số_lượng>` | `sdanhmuc`")
    return "\n".join(lines)


def buy_stock(discord_id: str, display_name: str, symbol_raw: str, qty: int) -> tuple[bool, str]:
    sym = (symbol_raw or "").strip().upper()
    n = int(qty)
    if sym not in COMPANIES or n <= 0 or n > 100_000:
        return False, "Cú pháp: `smuacp <MÃ> <số_lượng>` (ví dụ: `smuacp NEXT 10`)."
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            _ensure_wallet_locked(conn, uid, display_name)
            stocks = {s["symbol"]: s for s in _seed_and_drift_stocks_locked(conn)}
            price = int(stocks[sym]["price"])
            total_cost = price * n
            cur = conn.execute(
                "UPDATE economy_wallets SET balance = balance - ?, updated_at = ? WHERE discord_id = ? AND balance >= ?",
                (total_cost, _now_iso(), uid, total_cost),
            )
            if cur.rowcount != 1:
                row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                have = int(row["balance"]) if row else 0
                return False, f"Cần **{total_cost:,} Xu** để mua {n:,} `{sym}` (bạn chỉ có **{have:,} Xu**)."
            hrow = conn.execute(
                "SELECT qty, avg_cost FROM stock_holdings WHERE discord_id = ? AND symbol = ?",
                (uid, sym),
            ).fetchone()
            old_q = int(hrow["qty"]) if hrow else 0
            old_avg = float(hrow["avg_cost"]) if hrow else 0.0
            new_q = old_q + n
            new_avg = ((old_q * old_avg) + total_cost) / new_q
            conn.execute(
                "INSERT INTO stock_holdings (discord_id, symbol, qty, avg_cost) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(discord_id, symbol) DO UPDATE SET qty = excluded.qty, avg_cost = excluded.avg_cost",
                (uid, sym, new_q, new_avg),
            )
            bal_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_bal = int(bal_row["balance"]) if bal_row else 0
            _record_tx_locked(conn, uid, "stock_buy", -total_cost, new_bal, f"Mua {n} {sym} @ {price}")
    return True, f"📈 Đã mua **{n:,} `{sym}`** giá **{price:,} Xu/cp** (Tổng: **-{total_cost:,} Xu**). Ví còn **{new_bal:,} Xu**."


def sell_stock(discord_id: str, display_name: str, symbol_raw: str, qty: int) -> tuple[bool, str]:
    sym = (symbol_raw or "").strip().upper()
    n = int(qty)
    if sym not in COMPANIES or n <= 0 or n > 100_000:
        return False, "Cú pháp: `sbancp <MÃ> <số_lượng>` (ví dụ: `sbancp NEXT 5`)."
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            _ensure_wallet_locked(conn, uid, display_name)
            stocks = {s["symbol"]: s for s in _seed_and_drift_stocks_locked(conn)}
            price = int(stocks[sym]["price"])
            hrow = conn.execute(
                "SELECT qty, avg_cost FROM stock_holdings WHERE discord_id = ? AND symbol = ?",
                (uid, sym),
            ).fetchone()
            have_q = int(hrow["qty"]) if hrow else 0
            if have_q < n:
                return False, f"Bạn chỉ đang nắm giữ **{have_q:,} `{sym}`**, không đủ bán **{n:,}**."
            avg_cost = float(hrow["avg_cost"])
            revenue = price * n
            profit = int(round((price - avg_cost) * n))
            new_q = have_q - n
            if new_q == 0:
                conn.execute("DELETE FROM stock_holdings WHERE discord_id = ? AND symbol = ?", (uid, sym))
            else:
                conn.execute("UPDATE stock_holdings SET qty = ? WHERE discord_id = ? AND symbol = ?", (new_q, uid, sym))
            conn.execute(
                "UPDATE economy_wallets SET balance = balance + ?, updated_at = ? WHERE discord_id = ?",
                (revenue, _now_iso(), uid),
            )
            bal_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_bal = int(bal_row["balance"]) if bal_row else revenue
            _record_tx_locked(conn, uid, "stock_sell", revenue, new_bal, f"Bán {n} {sym} @ {price} (lãi/lỗ {profit:+,})")
    return True, (
        f"📉 Đã bán **{n:,} `{sym}`** giá **{price:,} Xu/cp** (Thu về: **+{revenue:,} Xu** | Lãi/lỗ: **{profit:+,} Xu**).\n"
        f"• Ví hiện tại: **{new_bal:,} Xu**"
    )


def get_portfolio_text(discord_id: str, display_name: str = "") -> str:
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            stocks = {s["symbol"]: int(s["price"]) for s in _seed_and_drift_stocks_locked(conn)}
            rows = conn.execute(
                "SELECT symbol, qty, avg_cost FROM stock_holdings WHERE discord_id = ? AND qty > 0 ORDER BY symbol ASC",
                (uid,),
            ).fetchall()
    if not rows:
        return "📊 Bạn chưa sở hữu cổ phiếu nào. Xem sàn bằng `scp`!"
    lines = [f"📊 **DANH MỤC CỔ PHIẾU — {display_name or uid}:**"]
    total_val = 0
    for r in rows:
        sym = str(r["symbol"])
        qty = int(r["qty"])
        cur_p = stocks.get(sym, 0)
        val = cur_p * qty
        pnl = int(round((cur_p - float(r["avg_cost"])) * qty))
        total_val += val
        lines.append(f"• `{sym}`: **{qty:,}** cp × {cur_p:,} = **{val:,} Xu** ({pnl:+,})")
    lines.append(f"• Tổng giá trị danh mục: **{total_val:,} Xu**")
    return "\n".join(lines)


# ==============================================================================
# 5. MINIGAMES MỚI (BẦU CUA, COIN FLIP, XÚC XẮC, CAO THẤP, VÒNG QUAY, ĐOÁN SỐ, LÌ XÌ)
# ==============================================================================
def play_baucua(discord_id: str, display_name: str, pick_raw: str, amount: int) -> tuple[bool, str]:
    pick = BAUCUA_ALIASES.get((pick_raw or "").strip().lower())
    if not pick:
        return False, "Chọn cửa hợp lệ: `bau`, `cua`, `tom`, `ca`, `ga`, `nai`."
    bet = min(_MAX_BET_DEFAULT, int(amount))
    if bet <= 0:
        return False, "Số Xu cược phải lớn hơn 0."
    ok, bal_after = atomic_spend_currency(discord_id, display_name, "xu", bet)
    if not ok:
        return False, f"Ví bạn không đủ **{bet:,} Xu** (hiện có **{bal_after:,} Xu**)."
    rolls = random.choices(list(BAUCUA_ITEMS.keys()), k=3)
    matches = rolls.count(pick)
    r_str = " | ".join(f"{BAUCUA_ITEMS[x][0]} {BAUCUA_ITEMS[x][1]}" for x in rolls)
    p_em, p_lbl = BAUCUA_ITEMS[pick]
    if matches > 0:
        payout = bet * (matches + 1)
        new_bal = add_currency(discord_id, display_name, "xu", payout)
        with _DB_LOCK:
            with _connect() as conn:
                _record_tx_locked(conn, str(discord_id), "baucua_win", payout - bet, new_bal, f"Bầu cua trúng x{matches+1} ({pick})")
        return True, f"🎲 **BẦU CUA:** {r_str}\n🎉 Cửa {p_em} **{p_lbl}** về **{matches} lần**! Bạn thắng **+{payout - bet:,} Xu** (nhận {payout:,} Xu). Ví: **{new_bal:,} Xu**"
    with _DB_LOCK:
        with _connect() as conn:
            _record_tx_locked(conn, str(discord_id), "baucua_lose", -bet, bal_after, f"Bầu cua thua ({pick})")
    return True, f"🎲 **BẦU CUA:** {r_str}\n💨 Cửa {p_em} **{p_lbl}** không về. Bạn mất **-{bet:,} Xu**. Ví: **{bal_after:,} Xu**"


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
        return False, "Số Xu cược phải lớn hơn 0."
    ok, bal_after = atomic_spend_currency(discord_id, display_name, "xu", bet)
    if not ok:
        return False, f"Ví bạn không đủ **{bet:,} Xu** (hiện có **{bal_after:,} Xu**)."
    res = random.choice(["h", "t"])
    lbl = "Ngửa (H)" if res == "h" else "Sấp (T)"
    if res == pick:
        payout = bet * 2
        new_bal = add_currency(discord_id, display_name, "xu", payout)
        with _DB_LOCK:
            with _connect() as conn:
                _record_tx_locked(conn, str(discord_id), "coinflip_win", bet, new_bal, f"Tung xu thắng ({lbl})")
        return True, f"{COIN_ICON} Đồng xu ra **{lbl}**! 🎉 Bạn thắng **+{bet:,} Xu**. Ví: **{new_bal:,} Xu**"
    with _DB_LOCK:
        with _connect() as conn:
            _record_tx_locked(conn, str(discord_id), "coinflip_lose", -bet, bal_after, f"Tung xu thua ({lbl})")
    return True, f"{COIN_ICON} Đồng xu ra **{lbl}**! 💨 Bạn thua **-{bet:,} Xu**. Ví: **{bal_after:,} Xu**"


def play_dice(discord_id: str, display_name: str, face: int, amount: int) -> tuple[bool, str]:
    if face < 1 or face > 6:
        return False, "Chọn mặt xúc xắc từ **1 đến 6**. Ví dụ: `sdice 6 100`."
    bet = min(_MAX_BET_DEFAULT, int(amount))
    if bet <= 0:
        return False, "Số Xu cược phải lớn hơn 0."
    ok, bal_after = atomic_spend_currency(discord_id, display_name, "xu", bet)
    if not ok:
        return False, f"Ví bạn không đủ **{bet:,} Xu** (hiện có **{bal_after:,} Xu**)."
    rolled = random.randint(1, 6)
    if rolled == face:
        payout = bet * 6
        new_bal = add_currency(discord_id, display_name, "xu", payout)
        with _DB_LOCK:
            with _connect() as conn:
                _record_tx_locked(conn, str(discord_id), "dice_win", payout - bet, new_bal, f"Xúc xắc trúng mặt {rolled}")
        return True, f"🎲 Xúc xắc lăn ra **{rolled}**! Trúng đậm **×6**: **+{payout - bet:,} Xu** (nhận {payout:,} Xu). Ví: **{new_bal:,} Xu**"
    with _DB_LOCK:
        with _connect() as conn:
            _record_tx_locked(conn, str(discord_id), "dice_lose", -bet, bal_after, f"Xúc xắc trượt ({face} vs {rolled})")
    return True, f"🎲 Xúc xắc lăn ra **{rolled}** (bạn chọn {face}). Mất **-{bet:,} Xu**. Ví: **{bal_after:,} Xu**"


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
        return False, "Số Xu cược phải lớn hơn 0."
    ok, bal_after = atomic_spend_currency(discord_id, display_name, "xu", bet)
    if not ok:
        return False, f"Ví bạn không đủ **{bet:,} Xu** (hiện có **{bal_after:,} Xu**)."
    base = random.randint(20, 80)
    nxt = random.randint(1, 100)
    won = (pick == "cao" and nxt > base) or (pick == "thap" and nxt < base)
    if nxt == base:
        new_bal = add_currency(discord_id, display_name, "xu", bet)
        return True, f"🃏 Số mốc **{base}** → rút ra **{nxt}** (Hòa!). Hoàn lại **{bet:,} Xu**. Ví: **{new_bal:,} Xu**"
    if won:
        payout = bet * 2
        new_bal = add_currency(discord_id, display_name, "xu", payout)
        with _DB_LOCK:
            with _connect() as conn:
                _record_tx_locked(conn, str(discord_id), "hilo_win", bet, new_bal, f"Cao thấp thắng ({base}->{nxt})")
        return True, f"🃏 Số mốc **{base}** → rút ra **{nxt}**! 🎉 Bạn thắng **+{bet:,} Xu**. Ví: **{new_bal:,} Xu**"
    with _DB_LOCK:
        with _connect() as conn:
            _record_tx_locked(conn, str(discord_id), "hilo_lose", -bet, bal_after, f"Cao thấp thua ({base}->{nxt})")
    return True, f"🃏 Số mốc **{base}** → rút ra **{nxt}**! 💨 Bạn thua **-{bet:,} Xu**. Ví: **{bal_after:,} Xu**"


def play_lucky_wheel(discord_id: str, display_name: str, mode: str = "xu") -> tuple[bool, str]:
    m = (mode or "xu").strip().lower()
    if m in ("orb", "orbs"):
        ok, rem = atomic_spend_currency(discord_id, display_name, "orbs", 10)
        if not ok:
            return False, f"🔮 **Vòng Quay Orbs** cần **10 {ORBS_ICON} Orbs** (bạn đang có **{rem}** Orbs)."
        roll = random.random()
        if roll < 0.03:
            add_currency(discord_id, display_name, "ruby", 1)
            return True, f"🔮 **VÒNG QUAY ORBS** (-10 Orbs): ✨ **JACKPOT!** Trúng **+1 {RUBY_ICON} Ngọc Hồng (Ruby)**!"
        if roll < 0.18:
            add_currency(discord_id, display_name, "kct", 3)
            return True, f"🔮 **VÒNG QUAY ORBS** (-10 Orbs): Trúng **+3 {KCT_ICON} Kim Cương Tím**!"
        if roll < 0.45:
            add_currency(discord_id, display_name, "ticket", 2)
            return True, f"🔮 **VÒNG QUAY ORBS** (-10 Orbs): Trúng **+2 {TICKET_ICON} Vé**!"
        xu = random.randint(400, 1800)
        bal = add_currency(discord_id, display_name, "xu", xu)
        return True, f"🔮 **VÒNG QUAY ORBS** (-10 Orbs): Trúng **+{xu:,} {COIN_ICON} Xu**! Ví: **{bal:,} Xu**"

    # Default: Xu wheel (500 Xu)
    ok, rem = atomic_spend_currency(discord_id, display_name, "xu", 500)
    if not ok:
        return False, f"🎡 **Vòng Quay May Mắn** cần **500 {COIN_ICON} Xu** (bạn đang có **{rem:,}** Xu)."
    roll = random.random()
    if roll < 0.06:
        add_currency(discord_id, display_name, "kct", 2)
        return True, f"🎡 **VÒNG QUAY XU** (-500 Xu): Trúng **+2 {KCT_ICON} Kim Cương Tím**!"
    if roll < 0.22:
        add_currency(discord_id, display_name, "orbs", 8)
        return True, f"🎡 **VÒNG QUAY XU** (-500 Xu): Trúng **+8 {ORBS_ICON} Orbs**!"
    if roll < 0.42:
        add_currency(discord_id, display_name, "ticket", 1)
        return True, f"🎡 **VÒNG QUAY XU** (-500 Xu): Trúng **+1 {TICKET_ICON} Vé**!"
    if roll < 0.80:
        xu = random.choice([250, 500, 750, 1000, 1500])
        bal = add_currency(discord_id, display_name, "xu", xu)
        return True, f"🎡 **VÒNG QUAY XU** (-500 Xu): Trúng **+{xu:,} {COIN_ICON} Xu**! Ví: **{bal:,} Xu**"
    return True, f"🎡 **VÒNG QUAY XU** (-500 Xu): Ôi trượt rồi, chúc may mắn lần sau! Ví: **{rem:,} Xu**"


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
        bal = add_currency(uid, display_name, "xu", 500)
        add_currency(uid, display_name, "orbs", 3)
        return True, f"🎯 **CHÍNH XÁC!** Số bí ẩn là **{target}**! Thưởng **+500 {COIN_ICON} Xu** và **+3 {ORBS_ICON} Orbs**. Ví: **{bal:,} Xu**"
    return True, f"🔢 Số bí ẩn là **{target}** (bạn đoán {guess}). Chưa trúng — thử lại sau 3 phút nhé!"


# ==============================================================================
# 6. LÌ XÌ KÊNH (slixi / snhanlixi)
# ==============================================================================
def create_red_envelope(creator_id: str, creator_name: str, total_amount: int, slots: int = 5) -> tuple[bool, str, str]:
    amt = int(total_amount)
    n_slots = max(2, min(20, int(slots)))
    if amt < n_slots * 10:
        return False, f"Số Xu lì xì tối thiểu cho {n_slots} suất là **{n_slots * 10:,} Xu**.", ""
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
                return False, f"Bạn không đủ **{amt:,} Xu** để phát lì xì (hiện có **{have:,} Xu**).", ""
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
        f"🧧 **{creator_name}** vừa tung phong bao lì xì **{amt:,} {COIN_ICON} Xu** ({n_slots} suất)!\n"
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
            except Exception:
                claims = {}
            if uid in claims:
                return False, f"Bạn đã nhận lì xì này rồi (**+{claims[uid]:,} Xu**)."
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
    return True, f"🧧 **{user_name}** đã bốc được **+{got:,} {COIN_ICON} Xu** từ lì xì của **{row['creator_name']}**! (Còn {new_rem_slots} suất)"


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
            if board == "kct":
                rows = conn.execute(
                    "SELECT display_name, kct AS val FROM economy_wallets WHERE kct > 0 ORDER BY kct DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return f"{KCT_ICON} **BXH Kim Cương Tím (KCT):**", [(str(r["display_name"]), f"**{int(r['val']):,} KCT**") for r in rows]
            if board == "orbs":
                rows = conn.execute(
                    "SELECT display_name, orbs AS val FROM economy_wallets WHERE orbs > 0 ORDER BY orbs DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return f"{ORBS_ICON} **BXH Orbs:**", [(str(r["display_name"]), f"**{int(r['val']):,} Orbs**") for r in rows]
            if board == "ruby":
                rows = conn.execute(
                    "SELECT display_name, rubies AS val FROM economy_wallets WHERE rubies > 0 ORDER BY rubies DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return f"{RUBY_ICON} **BXH Ngọc Hồng (Ruby):**", [(str(r["display_name"]), f"**{int(r['val']):,} Ruby**") for r in rows]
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
                    out.append((str(nr["display_name"]) if nr else uid, f"**{val:,} Xu**"))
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
