"""
economy_plus.py — Mở rộng hệ thống kinh tế & minigame kiểu MingSengBot cho Linh Lung Bot.

Bao gồm:
1. Đa tiền tệ (Ngân phiếu/np, Xu/xu, Văn ngọc khóa/vnk, Văn ngọc mây/vnm, Văn ngọc nạp/vnn) & quy đổi Xu.
2. Việc làm công ty (SUSI, VAPH, NEXT, ECOS, MEDX, LOGX, WOOD) & thăng tiến.
3. Thị trường cổ phiếu ảo & danh mục đầu tư.
4. Minigame mới: Bầu cua (sbc), Tung đồng xu (scf), Xúc xắc (sdice), Cao thấp (sct),
   Vòng quay Ngân phiếu/Văn ngọc khóa (svq), Đoán số bí ẩn (sdoanso), Lì xì kênh (slixi / snhanlixi).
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
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

try:
    import discord
except ImportError:  # pragma: no cover
    discord = None  # type: ignore[assignment]

from shared.currency import CURRENCY_COLUMNS, LEGACY_KEY_MAP, MAX_TOKEN_AMOUNT
from shared.game_constants import gen_short_id
from services.db_core import _DB_LOCK, _connect

_VN_TZ = timezone(timedelta(hours=7))

# ==============================================================================
# 1. CẤU HÌNH ĐA TIỀN TỆ, CÔNG TY, CỔ PHIẾU & DANH HIỆU
# ==============================================================================
def _currency_icon(new_env: str, legacy_env: str, default: str) -> str:
    """Đọc icon theo tên biến MỚI, vẫn chấp nhận biến cũ để không phá .env hiện có."""
    raw = os.getenv(new_env) or os.getenv(legacy_env) or default
    return (raw or default).strip() or default


NGANPHIEU_ICON = _currency_icon("NGANPHIEU_ICON", "COIN_ICON", "🪙")
XU_ICON = _currency_icon("XU_ICON", "TICKET_ICON", "🎫")
VANNGOCKHOA_ICON = _currency_icon("VANNGOCKHOA_ICON", "ORBS_ICON", "🔮")
VANNGOCMAY_ICON = _currency_icon("VANNGOCMAY_ICON", "RUBY_ICON", "♦️")
VANNGOCNAP_ICON = _currency_icon("VANNGOCNAP_ICON", "KCT_ICON", "💎")
FISH_ICON = os.getenv("FISH_ICON", "🐟").strip() or "🐟"

# Bí danh cũ — giữ để mọi module đang import COIN_ICON/TICKET_ICON... không phải sửa.
COIN_ICON = NGANPHIEU_ICON
TICKET_ICON = XU_ICON
KCT_ICON = VANNGOCNAP_ICON
ORBS_ICON = VANNGOCKHOA_ICON
RUBY_ICON = VANNGOCMAY_ICON

# 5 loại tiền "Nghịch Thủy Hàn". Key nội bộ KHÔNG dùng dấu gạch dưới `_`.
# Tên cột SQLite giữ nguyên 100% (xem shared/currency.py) nên không cần migration schema.
#   nganphieu (np)  <- cũ "xu"     -> cột balance   | chuyển P2P được
#   xu        (xu)  <- cũ "ticket" -> cột tickets   | chuyển P2P được
#   vanngockhoa(vnk)<- cũ "orbs"   -> cột orbs      | KHÔNG chuyển P2P
#   vanngocmay(vnm) <- cũ "ruby"   -> cột rubies    | KHÔNG chuyển P2P, giới hạn
#   vanngocnap(vnn) <- cũ "kct"    -> cột kct       | chuyển P2P được
CURRENCY_META: dict[str, dict[str, Any]] = {
    "nganphieu": {
        "col": CURRENCY_COLUMNS["nganphieu"],
        "abbr": "np",
        "label": "Ngân phiếu",
        "emoji": NGANPHIEU_ICON,
        "transferable": True,
        "aliases": ("nganphieu", "np", "phieu", "giaybac", "coin", "coins", "gold", "tien"),
    },
    "xu": {
        "col": CURRENCY_COLUMNS["xu"],
        "abbr": "xu",
        "label": "Xu",
        "emoji": XU_ICON,
        "transferable": True,
        "aliases": ("xu", "ve", "vé", "sukien"),
    },
    "vanngockhoa": {
        "col": CURRENCY_COLUMNS["vanngockhoa"],
        "abbr": "vnk",
        "label": "Văn ngọc khóa",
        "emoji": VANNGOCKHOA_ICON,
        "transferable": False,
        "aliases": ("vanngockhoa", "vnk", "khoa", "ngocxanh"),
    },
    "vanngocmay": {
        "col": CURRENCY_COLUMNS["vanngocmay"],
        "abbr": "vnm",
        "label": "Văn ngọc mây",
        "emoji": VANNGOCMAY_ICON,
        "transferable": False,
        "limited": True,
        "aliases": ("vanngocmay", "vnm", "may", "ngochong", "hongngoc"),
    },
    "vanngocnap": {
        "col": CURRENCY_COLUMNS["vanngocnap"],
        "abbr": "vnn",
        "label": "Văn ngọc nạp",
        "emoji": VANNGOCNAP_ICON,
        "transferable": True,
        "aliases": ("vanngocnap", "vnn", "nap", "kimcuong", "kimcuongtim"),
    },
}
TRANSFERABLE_CURRENCIES = tuple(k for k, m in CURRENCY_META.items() if m.get("transferable"))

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
    "tanthu": {"name": "Tân Thủ Linh Lung", "currency": "nganphieu", "cost": 0, "desc": "Danh hiệu khởi đầu miễn phí"},
    "canthu": {"name": "Đệ Nhất Cần Thủ", "currency": "nganphieu", "cost": 5000, "desc": "Người yêu sông nước"},
    "thomo": {"name": "Chúa Tể Hầm Mỏ", "currency": "nganphieu", "cost": 6000, "desc": "Chuyên gia đào quặng"},
    "cophieu": {"name": "Cá Mập Chứng Khoán", "currency": "vanngocnap", "cost": 15, "desc": "Nhà đầu tư lão luyện"},
    "daigia": {"name": "Đại Gia Trà Quán", "currency": "vanngocnap", "cost": 30, "desc": "Phú hộ nổi danh khắp bang"},
    "bavuong": {"name": "Bá Vương Giải Trí", "currency": "vanngocmay", "cost": 2, "desc": "Danh hiệu huyền thoại bằng Văn ngọc mây"},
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

# Ví có discord_id thuộc danh sách này bị coi là rác, không nhận quà all.
_INVALID_WALLET_IDS = frozenset({"0", "none", "null", "nan", "undefined", "-1"})


def _now_iso() -> str:
    return datetime.now(_VN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _fmt_wait(sec: float) -> str:
    s = max(1, int(sec + 0.999))
    m, r = divmod(s, 60)
    if m > 0:
        return f"{m}p {r}s" if r else f"{m}p"
    return f"{r}s"


def _gen_short_id(prefix: str = "", length: int = 6) -> str:
    """Giữ tên cũ để tương thích; triển khai thật nằm ở shared.game_constants."""
    return gen_short_id(prefix, length)


def normalize_currency(raw: str) -> str | None:
    """Chuẩn hóa tên/viết tắt/key cũ về key tiền tệ mới; ``None`` nếu không hợp lệ."""
    tok = (raw or "").strip().lower()
    if tok in CURRENCY_META:
        return tok
    for key, meta in CURRENCY_META.items():
        if tok in meta["aliases"]:
            return key
    return LEGACY_KEY_MAP.get(tok)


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
        val = int((Decimal(s) * Decimal(mult)).to_integral_value(rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        return None
    if val <= 0 or val > MAX_TOKEN_AMOUNT:
        # Trần 1e15: vượt int64/1e15 sẽ tràn khi bind SQLite hoặc bị đổi thành REAL.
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


def _record_tx_locked(
    conn, uid: str, tx_type: str, amount: int, bal_after: int, note: str = "", currency: str = "nganphieu"
) -> None:
    conn.execute(
        "INSERT INTO game_transactions (discord_id, tx_type, amount, balance_after, currency, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (uid, tx_type[:32], int(amount), int(bal_after), str(currency or "nganphieu")[:24], note[:240], _now_iso()),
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
                "nganphieu": int(w.get("balance", 0) or 0),
                "xu": tickets,
                "vanngocnap": int(w.get("kct", 0) or 0),
                "vanngockhoa": int(w.get("orbs", 0) or 0),
                "vanngocmay": int(w.get("rubies", 0) or 0),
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
        f"• **{mw['nganphieu']:,}** {COIN_ICON} Ngân phiếu  |  **{mw['xu']:,}** {TICKET_ICON} Xu  |  **{mw['vanngocnap']:,}** {KCT_ICON} Văn ngọc nạp\n"
        f"• **{mw['vanngockhoa']:,}** {ORBS_ICON} Văn ngọc khóa  |  **{mw['vanngocmay']:,}** {RUBY_ICON} Văn ngọc mây  |  **{mw['fish']:,}** {FISH_ICON} Lượt câu\n"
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
            if ckey == "xu":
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
            if ckey == "xu":
                conn.execute(
                    "UPDATE game_stats SET tickets = MAX(0, tickets - ?), updated_at = ? WHERE discord_id = ?",
                    (amt, _now_iso(), uid),
                )
            row = conn.execute(f"SELECT {col} AS v FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            return True, int(row["v"]) if row else 0


def _wallet_before_locked(conn, uid: str, ckey: str) -> int:
    """Số dư *hiệu dụng* trước khi admin điều chỉnh (Xu lấy max ví/game_stats như ``get_multi_wallet``)."""
    col = CURRENCY_META[ckey]["col"]
    row = conn.execute(f"SELECT {col} AS v FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
    before = int(row["v"] or 0) if row else 0
    if ckey == "xu":
        st = conn.execute("SELECT tickets FROM game_stats WHERE discord_id = ?", (uid,)).fetchone()
        if st:
            before = max(before, int(st["tickets"] or 0))
    return before


def _sync_game_stats_tickets_locked(conn, uid: str, display_name: str, value: int, *, absolute: bool) -> None:
    """Đồng bộ cột ``game_stats.tickets`` theo đúng cột ``tickets`` của ví (Xu)."""
    now_s = _now_iso()
    if absolute:
        conn.execute(
            "INSERT INTO game_stats (discord_id, display_name, tickets, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(discord_id) DO UPDATE SET tickets = ?, updated_at = excluded.updated_at",
            (uid, (display_name or uid)[:80], max(0, int(value)), now_s, max(0, int(value))),
        )
        return
    conn.execute(
        "INSERT INTO game_stats (discord_id, display_name, tickets, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(discord_id) DO UPDATE SET tickets = MAX(0, tickets + ?), updated_at = excluded.updated_at",
        (uid, (display_name or uid)[:80], max(0, int(value)), now_s, int(value)),
    )


def admin_adjust_currency(
    discord_id: str,
    display_name: str,
    currency_key: str,
    delta: int,
    reason: str = "",
) -> tuple[int, int, int]:
    """Cộng/trừ **một loại tiền bất kỳ** cho admin trong 1 transaction SQLite nguyên tử.

    * Không cho số dư âm: ``delta`` vượt quá số dư chỉ trừ tới 0 (``actual_delta`` phản ánh đúng).
    * Đồng bộ ``game_stats.tickets`` khi điều chỉnh **Xu**.
    * Ghi lịch sử giao dịch (``game_transactions``) ngay trong cùng transaction.

    Trả về ``(before, actual_delta, after)``.
    """
    ckey = normalize_currency(currency_key)
    if not ckey:
        raise ValueError(f"Loại tiền tệ không hợp lệ: {currency_key!r}")
    col = CURRENCY_META[ckey]["col"]
    label = CURRENCY_META[ckey]["label"]
    uid = str(discord_id).strip()
    if not uid:
        raise ValueError("discord_id rỗng.")
    d = int(delta)
    note = (reason or "").strip()[:120] or "Admin điều chỉnh"
    now_s = _now_iso()
    with _DB_LOCK:
        with _connect() as conn:
            exists = conn.execute("SELECT discord_id FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            if not exists:
                conn.execute(
                    "INSERT INTO economy_wallets "
                    "(discord_id, display_name, balance, tickets, orbs, rubies, kct, last_daily_date, streak, updated_at, title, province) "
                    "VALUES (?, ?, 0, 0, 0, 0, 0, '', 0, ?, '', '')",
                    (uid, (display_name or uid)[:80], now_s),
                )
            before = _wallet_before_locked(conn, uid, ckey)
            after = max(0, before + d)
            actual_delta = after - before
            conn.execute(
                f"UPDATE economy_wallets SET {col} = ?, display_name = COALESCE(NULLIF(?, ''), display_name), updated_at = ? "
                "WHERE discord_id = ?",
                (after, (display_name or "")[:80], now_s, uid),
            )
            if ckey == "xu":
                _sync_game_stats_tickets_locked(conn, uid, display_name, after, absolute=True)
            _record_tx_locked(
                conn,
                uid,
                "admin_add" if actual_delta >= 0 else "admin_sub",
                actual_delta,
                after,
                f"{note} ({label})",
                currency=ckey,
            )
            return before, actual_delta, after


def admin_gift_all(
    currency_key: str,
    amount: int,
    reason: str = "",
    exclude_ids=None,
) -> tuple[int, int]:
    """Phát **miễn phí** một loại tiền cho toàn bộ ví hợp lệ trong ``economy_wallets``.

    * Không trừ ví của admin (tiền được phát thêm, không lấy từ ai).
    * Bỏ qua ``exclude_ids`` (bot IDs, ID không hợp lệ...).
    * Chỉ nhận ví có ``discord_id`` khác rỗng (bỏ ví rác kiểu ``0``/``none``).

    Trả về ``(số người nhận, tổng số tiền đã phát)``.
    """
    ckey = normalize_currency(currency_key)
    if not ckey:
        raise ValueError(f"Loại tiền tệ không hợp lệ: {currency_key!r}")
    amt = int(amount)
    if amt <= 0:
        raise ValueError("Số lượng phát phải lớn hơn 0.")
    col = CURRENCY_META[ckey]["col"]
    label = CURRENCY_META[ckey]["label"]
    note = (reason or "").strip()[:120] or "Tặng quà toàn server"
    excluded = {str(x).strip() for x in (exclude_ids or ()) if str(x).strip()}
    # Tự loại trừ tài khoản bot của hệ thống (char_1/char_2/cmd_bot) nếu đã đăng nhập.
    from services.discord_sender import get_bot_client

    for _char_key in ("char_1", "char_2", "cmd_bot"):
        _bot_user = getattr(get_bot_client(_char_key), "user", None)
        _bot_id = getattr(_bot_user, "id", None)
        if _bot_id is not None:
            excluded.add(str(_bot_id))
    now_s = _now_iso()
    recipients = 0
    total = 0
    tx_rows: list[tuple[str, str, int, int, str, str, str]] = []
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute("SELECT discord_id FROM economy_wallets").fetchall()
            for r in rows:
                uid = str(r["discord_id"] or "").strip()
                if not uid or uid.lower() in _INVALID_WALLET_IDS or uid in excluded:
                    continue
                before = _wallet_before_locked(conn, uid, ckey)
                after = before + amt
                conn.execute(
                    f"UPDATE economy_wallets SET {col} = {col} + ?, updated_at = ? WHERE discord_id = ?",
                    (amt, now_s, uid),
                )
                if ckey == "xu":
                    _sync_game_stats_tickets_locked(conn, uid, "", amt, absolute=False)
                tx_rows.append((uid, "admin_gift", amt, after, ckey, f"{note} ({label})", now_s))
                recipients += 1
                total += amt
            if tx_rows:
                conn.executemany(
                    "INSERT INTO game_transactions (discord_id, tx_type, amount, balance_after, currency, note, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    tx_rows,
                )
    return recipients, total


def transfer_currency(
    from_id: str, from_name: str, to_id: str, to_name: str, currency: str, amount: int
) -> tuple[bool, str]:
    ckey = normalize_currency(currency)
    if not ckey:
        return False, "Loại tiền không hợp lệ. Hỗ trợ: `np` (Ngân phiếu), `xu` (Xu), `vnn` (Văn ngọc nạp)."
    amt = int(amount)
    if amt <= 0:
        return False, "Số lượng chuyển phải lớn hơn 0."
    if str(from_id) == str(to_id):
        return False, "Không thể tự chuyển cho chính mình."
    meta = CURRENCY_META[ckey]
    if not meta.get("transferable", True):
        return False, (
            f"{meta['emoji']} **{meta['label']}** là loại tiền khóa, không thể chuyển P2P. "
            "Chỉ chuyển được **Ngân phiếu**, **Xu** và **Văn ngọc nạp**."
        )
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
            # Sổ cái 2 chiều: thiếu 2 dòng này thì mọi lệnh chuyển tiền P2P (schuyen/
            # stangtien) vô hình trong `sls` và trong audit — không thể truy vết khi có
            # lỗi nhân bản tiền. Ghi trong cùng transaction với bút toán ví.
            bal_from = conn.execute(
                f"SELECT {col} AS v FROM economy_wallets WHERE discord_id = ?", (str(from_id),)
            ).fetchone()
            bal_to = conn.execute(
                f"SELECT {col} AS v FROM economy_wallets WHERE discord_id = ?", (str(to_id),)
            ).fetchone()
            _record_tx_locked(
                conn, str(from_id), "transfer_out", -amt,
                int(bal_from["v"]) if bal_from else 0, f"Chuyển cho {to_name}",
                currency=ckey,
            )
            _record_tx_locked(
                conn, str(to_id), "transfer_in", amt,
                int(bal_to["v"]) if bal_to else 0, f"Nhận từ {from_name}",
                currency=ckey,
            )
            if ckey == "xu":
                conn.execute("UPDATE game_stats SET tickets = MAX(0, tickets - ?) WHERE discord_id = ?", (amt, str(from_id)))
                conn.execute(
                    "INSERT INTO game_stats (discord_id, display_name, tickets, updated_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(discord_id) DO UPDATE SET tickets = tickets + ?",
                    (str(to_id), (to_name or str(to_id))[:80], amt, _now_iso(), amt),
                )
    return True, f"💸 **{from_name}** đã chuyển **{amt:,} {meta['emoji']} {meta['label']}** cho **{to_name}**!"


def award_daily_bonus_currencies(discord_id: str, display_name: str, streak: int) -> list[str]:
    """Thưởng thêm Xu, Văn ngọc khóa và cơ hội Văn ngọc nạp khi điểm danh hằng ngày."""
    uid = str(discord_id)
    orbs_gain = min(8, 3 + streak // 3)
    ticket_gain = 1 if (streak % 7 == 0 or random.random() < 0.15) else 0
    kct_gain = 1 if random.random() < 0.05 else 0

    parts = [f"+{orbs_gain} {ORBS_ICON} Văn ngọc khóa"]
    add_currency(uid, display_name, "vanngockhoa", orbs_gain)
    if ticket_gain:
        add_currency(uid, display_name, "xu", ticket_gain)
        parts.append(f"+{ticket_gain} {TICKET_ICON} Xu")
    if kct_gain:
        add_currency(uid, display_name, "vanngocnap", kct_gain)
        parts.append(f"+{kct_gain} {KCT_ICON} Văn ngọc nạp")
    return parts


def convert_ticket_to_xu(discord_id: str, display_name: str, qty: int = 1) -> tuple[bool, str]:
    """Đổi **Xu** (cột tickets) sang **Ngân phiếu** (cột balance).

    Giữ nguyên tên hàm để lệnh cũ ``sdve`` vẫn chạy; nhãn hiển thị theo tên tiền mới.
    """
    n = max(1, min(100, int(qty)))
    ok, rem_xu = atomic_spend_currency(discord_id, display_name, "xu", n)
    if not ok:
        return False, f"Bạn không đủ **{n} {TICKET_ICON} Xu** để quy đổi (hiện có **{rem_xu}** Xu)."
    total_np = sum(random.randint(100, 1000) for _ in range(n))
    new_bal = add_currency(discord_id, display_name, "nganphieu", total_np)
    with _DB_LOCK:
        with _connect() as conn:
            _record_tx_locked(conn, str(discord_id), "xu_to_nganphieu", total_np, new_bal, f"Đổi {n} Xu -> {total_np:,} Ngân phiếu")
    return True, (
        f"{TICKET_ICON} Đã quy đổi **{n} Xu** nhận được **+{total_np:,} {COIN_ICON} Ngân phiếu**!\n"
        f"• Số dư mới: **{new_bal:,} Ngân phiếu** | Còn lại: **{rem_xu} Xu**"
    )


# ==============================================================================
# 3. HỆ THỐNG VIỆC LÀM CÔNG TY (JOB SIMULATOR)
# ==============================================================================
def _work_cooldown_sec(code: str) -> float:
    """Hồi chiêu ca làm theo đúng cấu hình công ty trong ``economy.job_ui.CORPORATIONS``.

    Trước đây ``_WORK_COOLDOWN_BY_COMPANY`` rỗng nên mọi công ty dùng 60 s trong khi
    text quảng cáo 10 phút -> vòi tiền nhanh gấp 10 lần. Import đặt trong hàm để tránh
    vòng import ``economy_plus`` <-> ``job_ui``; kết quả được cache lại.
    """
    key = str(code or "").strip().upper()
    cached = _WORK_COOLDOWN_BY_COMPANY.get(key)
    if cached:
        return cached
    cd = _WORK_COOLDOWN_SEC
    try:
        from economy.job_ui import CORPORATIONS

        info = CORPORATIONS.get(key) or {}
        configured = float(info.get("work_cd_sec") or 0.0)
        if configured > 0:
            cd = configured
    except (ImportError, TypeError, ValueError):
        cd = _WORK_COOLDOWN_SEC
    _WORK_COOLDOWN_BY_COMPANY[key] = cd
    return cd


def get_job_list_text() -> str:
    lines = ["🏢 **DANH SÁCH CÔNG TY TUYỂN DỤNG** (dùng `sxinviec <MÃ>` để ứng tuyển):"]
    for code, info in COMPANIES.items():
        lines.append(f"• `{code}` — **{info['name']}** ({info['sector']}) | Lương cơ bản: **{info['base_salary']} Ngân phiếu/ca**")
    cooldowns = sorted({int(_work_cooldown_sec(c) // 60) for c in COMPANIES})
    cd_txt = f"{cooldowns[0]}" if len(cooldowns) == 1 else f"{cooldowns[0]}–{cooldowns[-1]}"
    lines.append(
        f"\nLàm ca bằng `swork` / `slamviec` (hồi chiêu **{cd_txt} phút** theo từng công ty, "
        "thưởng thêm Văn ngọc khóa & XP thăng chức)."
    )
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
            row = conn.execute(
                "SELECT company, position_idx, contract_days, joined_ts FROM user_jobs WHERE discord_id = ?", (uid,)
            ).fetchone()
            if row and row["company"] == code:
                return False, f"Bạn hiện đang làm tại **{COMPANIES[code]['name']}** rồi!"
            if row and int(row["contract_days"] or 0) > 0 and str(row["company"] or "") and float(row["joined_ts"] or 0.0) > 0:
                # Đang có hợp đồng v2 (có phí + điều khoản + phạt nghỉ sớm). Cho đổi công ty
                # tự do ở đây là đường vòng để trốn phạt và gate 3 ngày của job_ui.
                return False, (
                    f"📄 Bạn đang có **hợp đồng {int(row['contract_days'])} ngày** tại "
                    f"**{COMPANIES.get(str(row['company']), {}).get('name', str(row['company']))}**. "
                    "Hãy dùng `snghiviec` để kết thúc hợp đồng trước khi ứng tuyển nơi khác."
                )
            conn.execute(
                "INSERT INTO user_jobs (discord_id, company, position_idx, shifts, xp, updated_at,"
                " contract_days, penalty_orbs, joined_ts, total_orbs, probation_orbs, total_salary_orbs,"
                " unpaid_salary_orbs, weekly_orbs, status, last_company)"
                " VALUES (?, ?, 0, 0, 0, ?, 0, 0, 0, 0, 0, 0, 0, 0, 'probation', '')"
                " ON CONFLICT(discord_id) DO UPDATE SET"
                " company = excluded.company, position_idx = 0, shifts = 0, xp = 0,"
                " updated_at = excluded.updated_at, contract_days = 0, penalty_orbs = 0, joined_ts = 0,"
                " total_orbs = 0, probation_orbs = 0, total_salary_orbs = 0, unpaid_salary_orbs = 0,"
                " weekly_orbs = 0, status = 'probation'",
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
        f"• Chức danh: **{pos_name}** (lương ước tính ~**{est_salary} Ngân phiếu/ca**)\n"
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
            # ``swork`` và lệnh riêng của công ty (``sjob*``/job_ui) là hai đường vào CÙNG
            # một ca làm, nên phải dùng chung khoá cooldown ``job_<MÃ>``. Trước đây
            # ``swork`` dùng khoá "work" riêng -> người chơi ăn lương 2 lần/phút.
            work_cd = _work_cooldown_sec(code)
            # Cùng khoá cooldown với job_ui.do_company_job -> không thể ăn lương 2 lần.
            wait = _try_cooldown_locked(conn, uid, f"job_{code}", work_cd)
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
        f"• Lương: **+{salary:,} {COIN_ICON} Ngân phiếu** | Thưởng: **+{orbs_gain} {ORBS_ICON} Văn ngọc khóa** | **+{xp_gain} XP**\n"
        f"• Ví hiện tại: **{new_bal:,} Ngân phiếu**{promo}"
    )


# ==============================================================================
# 4. THỊ TRƯỜNG CỔ PHIẾU ẢO (STOCK MARKET)
# ==============================================================================
def _seed_and_drift_stocks_locked(conn) -> list[dict[str, Any]]:
    """Trả về bảng giá cổ phiếu từ **một nguồn duy nhất** (``economy.stock_ui``).

    Trước đây hàm này tự chèn 7 mã với ``COMPANIES[...]["base_price"]`` (giá legacy
    95–210) trong khi ``economy/stock_ui.STOCK_CATALOG`` niêm yết 21 mã với giá thật
    (2.663–12.155.814). Vì ``get_portfolio_text`` (lệnh ``sdanhmuc``) chạm hàm này
    trước ``scp``, một DB mới tinh có thể bị ghi giá legacy vĩnh viễn cho 7 mã
    (NEXT 210 thay vì 484.927) — sai lệch ~2.300 lần và không tự phục hồi.

    Uỷ quyền cho ``stock_ui.ensure_and_drift_all_stocks_locked`` (nguồn giá duy nhất,
    drift 10 phút, giữ nguyên ``total_shares``/``bankrupt``/lịch sử giá). Import đặt
    trong hàm để tránh vòng import ``economy_plus`` <-> ``stock_ui``.
    """
    from economy import stock_ui

    all_stocks = stock_ui.ensure_and_drift_all_stocks_locked(conn)
    return list(all_stocks.values())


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
        lines.append(f"• `{st['symbol']}` **{st['name']}** — **{price:,} Ngân phiếu** ({arrow} {pct:+.1f}%)")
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
                return False, f"Cần **{total_cost:,} Ngân phiếu** để mua {n:,} `{sym}` (bạn chỉ có **{have:,} Ngân phiếu**)."
            hrow = conn.execute(
                "SELECT qty, avg_cost FROM stock_holdings WHERE discord_id = ? AND symbol = ?",
                (uid, sym),
            ).fetchone()
            old_q = int(hrow["qty"]) if hrow else 0
            old_avg = Decimal(str(hrow["avg_cost"])) if hrow else Decimal("0")
            new_q = old_q + n
            new_avg = float(
                (((Decimal(old_q) * old_avg) + Decimal(total_cost)) / Decimal(new_q)).quantize(
                    Decimal("0.0001"), rounding=ROUND_HALF_UP
                )
            )
            conn.execute(
                "INSERT INTO stock_holdings (discord_id, symbol, qty, avg_cost) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(discord_id, symbol) DO UPDATE SET qty = excluded.qty, avg_cost = excluded.avg_cost",
                (uid, sym, new_q, new_avg),
            )
            bal_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_bal = int(bal_row["balance"]) if bal_row else 0
            _record_tx_locked(conn, uid, "stock_buy", -total_cost, new_bal, f"Mua {n} {sym} @ {price}")
    return True, f"📈 Đã mua **{n:,} `{sym}`** giá **{price:,} Ngân phiếu/cp** (Tổng: **-{total_cost:,} Ngân phiếu**). Ví còn **{new_bal:,} Ngân phiếu**."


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
            avg_cost = Decimal(str(hrow["avg_cost"]))
            revenue = price * n
            profit = int(((Decimal(price) - avg_cost) * Decimal(n)).to_integral_value(rounding=ROUND_HALF_UP))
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
        f"📉 Đã bán **{n:,} `{sym}`** giá **{price:,} Ngân phiếu/cp** (Thu về: **+{revenue:,} Ngân phiếu** | Lãi/lỗ: **{profit:+,} Ngân phiếu**).\n"
        f"• Ví hiện tại: **{new_bal:,} Ngân phiếu**"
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
        pnl = int(((Decimal(cur_p) - Decimal(str(r["avg_cost"]))) * Decimal(qty)).to_integral_value(rounding=ROUND_HALF_UP))
        total_val += val
        lines.append(f"• `{sym}`: **{qty:,}** cp × {cur_p:,} = **{val:,} Ngân phiếu** ({pnl:+,})")
    lines.append(f"• Tổng giá trị danh mục: **{total_val:,} Ngân phiếu**")
    return "\n".join(lines)


# ==============================================================================
# 5. MINIGAMES MỚI (BẦU CUA, COIN FLIP, XÚC XẮC, CAO THẤP, VÒNG QUAY, ĐOÁN SỐ, LÌ XÌ)
# ==============================================================================
# Re-export mini-games, lì xì, danh hiệu & BXH mở rộng từ economy/economy_games_service.py
from economy.economy_games_service import (  # noqa: E402,F401
    play_baucua,
    play_coinflip,
    play_dice,
    play_hilo,
    play_lucky_wheel,
    play_guess_number,
    create_red_envelope,
    claim_red_envelope,
    handle_title_command,
    set_province,
    get_extended_leaderboard,
)
if discord is not None:
    from economy.economy_games_service import RedEnvelopeView  # noqa: F401
