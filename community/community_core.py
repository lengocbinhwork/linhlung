"""community_core.py — Ví xu, kho đồ, bộ sưu tập, câu cá, đào mỏ & cửa hàng (tách từ community_features.py)."""
from shared.app_state import get_state

from shared.logger_setup import get_logger
from shared.errors import DB_ERRORS
_log = get_logger("community_features")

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
except ImportError:
    discord = None  # type: ignore[assignment]

from shared.config import (
    HALL_OF_FAME_CHANNEL_ID,
    SECT_CHANNEL_ID,
    get_activity_roles_config,
    get_sects_roles_config,
    get_shop_items_config,
)
from services.db_core import _DB_LOCK, _connect
from services.utils import format_member_roles_str, get_member_roles

_VN_TZ = timezone(timedelta(hours=7))
COIN_ICON = (os.getenv("NGANPHIEU_ICON") or os.getenv("COIN_ICON") or "🪙").strip() or "🪙"
_FISH_COOLDOWN_SEC = 5 * 60.0   # 5 phút (300 giây)
_MINE_COOLDOWN_SEC = 7 * 60.0   # 7 phút (420 giây)
_HUNT_COOLDOWN_SEC = 4 * 60.0   # 4 phút (240 giây)
_CHOP_COOLDOWN_SEC = 8 * 60.0   # 8 phút (480 giây)

_TAIXIU_BET_DURATION_SEC = 30.0  # Đếm ngược đặt cược 30 giây
_TAIXIU_COOLDOWN_SEC = 15.0      # Giãn cách giữa 2 phiên 15 giây
_TAIXIU_MAX_BET = 500_000        # Cược tối đa mỗi lần đặt
_FIRST_LOGIN_EVENT_ID = "first_login_10k"
_FIRST_LOGIN_EVENT_REWARD = 10_000
_TAIXIU_ROUNDS: dict[int, dict[str, Any]] = {}
_TAIXIU_COOLDOWN_UNTIL: dict[int, float] = {}

TAIXIU_SUM_MULTIPLIERS: dict[int, int] = {
    3: 150, 4: 50, 5: 20, 6: 15, 7: 12, 8: 8, 9: 7, 10: 6,
    11: 6, 12: 7, 13: 8, 14: 12, 15: 15, 16: 20, 17: 50, 18: 150,
}

_BUYABLE_SECTIONS = ("tools", "weapons", "axes", "pets")
_SELLABLE_SECTIONS = ("fish", "ores", "beasts", "woods", "ingots", "forest_finds")


def _format_wait_time(remaining_sec: float) -> str:
    total = max(1, int(remaining_sec + 0.999))
    mins, secs = divmod(total, 60)
    if mins > 0 and secs > 0:
        return f"{mins} phút {secs} giây"
    if mins > 0:
        return f"{mins} phút"
    return f"{secs} giây"


def _now_iso() -> str:
    return datetime.now(_VN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _today_vn() -> str:
    return datetime.now(_VN_TZ).strftime("%Y-%m-%d")


def _xp_for_next_level(level: int) -> int:
    """XP cần để lên từ level hiện tại sang level + 1."""
    return 50 + int(level) * 20


def _find_shop_item(item_id: str) -> tuple[str, dict[str, Any]] | tuple[None, None]:
    cfg = get_shop_items_config()
    target = (item_id or "").strip().lower()
    for section in ("tools", "weapons", "axes", "pets", "fish", "ores", "beasts", "woods", "ingots", "forest_finds"):
        for item in cfg.get(section) or []:
            if str(item.get("id", "")).lower() == target:
                return section, item
    return None, None


# ==============================================================================
# 1. VÍ XU & KHO ĐỒ (INVENTORY)
# ==============================================================================
def get_or_create_wallet(discord_id: str, display_name: str = "") -> dict[str, Any]:
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute("SELECT * FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            if row:
                if display_name and row["display_name"] != display_name:
                    conn.execute(
                        "UPDATE economy_wallets SET display_name = ?, updated_at = ? WHERE discord_id = ?",
                        (display_name[:80], _now_iso(), uid),
                    )
                return dict(row)
            now_s = _now_iso()
            conn.execute(
                "INSERT INTO economy_wallets (discord_id, display_name, balance, last_daily_date, streak, updated_at) VALUES (?, ?, 100, '', 0, ?)",
                (uid, (display_name or uid)[:80], now_s),
            )
            return {
                "discord_id": uid,
                "display_name": (display_name or uid)[:80],
                "balance": 100,
                "last_daily_date": "",
                "streak": 0,
                "updated_at": now_s,
            }


def add_coins(discord_id: str, amount: int, display_name: str = "") -> int:
    uid = str(discord_id)
    get_or_create_wallet(uid, display_name)
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute(
                "UPDATE economy_wallets SET balance = MAX(0, balance + ?), display_name = COALESCE(NULLIF(?, ''), display_name), updated_at = ? WHERE discord_id = ?",
                (int(amount), display_name[:80], _now_iso(), uid),
            )
            row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            return int(row["balance"]) if row else 0


def atomic_spend_coins(discord_id: str, amount: int, display_name: str = "") -> tuple[bool, int]:
    """Trừ xu nguyên tử trong SQLite để chống TOCTOU / đặt cược trùng khi gửi nhiều lệnh song song."""
    uid = str(discord_id)
    amt = int(amount)
    if amt <= 0:
        return False, int(get_or_create_wallet(uid, display_name)["balance"])
    get_or_create_wallet(uid, display_name)
    with _DB_LOCK:
        with _connect() as conn:
            cur = conn.execute(
                "UPDATE economy_wallets SET balance = balance - ?, display_name = COALESCE(NULLIF(?, ''), display_name), updated_at = ? "
                "WHERE discord_id = ? AND balance >= ?",
                (amt, display_name[:80], _now_iso(), uid, amt),
            )
            row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            bal = int(row["balance"]) if row else 0
            return cur.rowcount == 1, bal




def admin_adjust_coins(discord_id: str, display_name: str, delta: int) -> tuple[int, int, int]:
    """Cộng/trừ xu nguyên tử cho admin trong 1 transaction. Trả (before_bal, actual_delta, after_bal)."""
    uid = str(discord_id)
    d = int(delta)
    get_or_create_wallet(uid, display_name)
    now_s = _now_iso()
    with _DB_LOCK:
        with _connect() as conn:
            row0 = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            before_bal = int(row0["balance"]) if row0 else 0
            after_bal = max(0, before_bal + d)
            actual_delta = after_bal - before_bal
            conn.execute(
                "UPDATE economy_wallets SET balance = ?, display_name = COALESCE(NULLIF(?, ''), display_name), updated_at = ? WHERE discord_id = ?",
                (after_bal, (display_name or "")[:80], now_s, uid),
            )
            return before_bal, actual_delta, after_bal


def claim_first_login_event(
    discord_id: str,
    display_name: str = "",
    event_id: str = _FIRST_LOGIN_EVENT_ID,
    reward: int = _FIRST_LOGIN_EVENT_REWARD,
) -> tuple[bool, int, int]:
    """Trao thưởng Event đăng nhập lần đầu (mỗi tài khoản chỉ nhận 1 lần, nguyên tử trong SQLite)."""
    uid = str(discord_id)
    eid = str(event_id)
    amt = max(0, int(reward))
    get_or_create_wallet(uid, display_name)
    now_s = _now_iso()
    with _DB_LOCK:
        with _connect() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO event_claims (discord_id, event_id, reward_coins, claimed_at) VALUES (?, ?, ?, ?)",
                (uid, eid, amt, now_s),
            )
            if cur.rowcount != 1:
                row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                return False, 0, int(row["balance"]) if row else 0
            conn.execute(
                "UPDATE economy_wallets SET balance = balance + ?, display_name = COALESCE(NULLIF(?, ''), display_name), updated_at = ? "
                "WHERE discord_id = ?",
                (amt, (display_name or "")[:80], now_s, uid),
            )
            row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_bal = int(row["balance"]) if row else amt
    record_tx(uid, "event", amt, new_bal, f"Event đăng nhập lần đầu (+{amt:,} Ngân phiếu)")
    return True, amt, new_bal


def claim_daily(discord_id: str, display_name: str = "") -> tuple[bool, int, int, int]:
    uid = str(discord_id)
    today = _today_vn()
    yesterday = (datetime.now(_VN_TZ) - timedelta(days=1)).strftime("%Y-%m-%d")
    get_or_create_wallet(uid, display_name)
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute(
                "SELECT balance, last_daily_date, streak FROM economy_wallets WHERE discord_id = ?",
                (uid,),
            ).fetchone()
            last_date = str(row["last_daily_date"]) if row else ""
            cur_bal = int(row["balance"]) if row else 0
            cur_streak = int(row["streak"]) if row else 0
            if last_date == today:
                return False, 0, cur_bal, cur_streak
            streak = cur_streak + 1 if last_date == yesterday else 1
            reward = 60 + min(streak * 10, 90)
            cur = conn.execute(
                "UPDATE economy_wallets SET balance = balance + ?, last_daily_date = ?, streak = ?, display_name = ?, updated_at = ? "
                "WHERE discord_id = ? AND last_daily_date != ?",
                (reward, today, streak, (display_name or uid)[:80], _now_iso(), uid, today),
            )
            if cur.rowcount != 1:
                row2 = conn.execute("SELECT balance, streak FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                return False, 0, int(row2["balance"]) if row2 else cur_bal, int(row2["streak"]) if row2 else cur_streak
            row2 = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            return True, reward, int(row2["balance"]) if row2 else cur_bal + reward, streak


def transfer_coins(from_id: str, from_name: str, to_id: str, to_name: str, amount: int) -> tuple[bool, str]:
    if amount <= 0:
        return False, "Số Ngân phiếu phải lớn hơn 0."
    if str(from_id) == str(to_id):
        return False, "Không thể tự tặng Ngân phiếu cho chính mình."
    get_or_create_wallet(str(from_id), from_name)
    get_or_create_wallet(str(to_id), to_name)
    with _DB_LOCK:
        with _connect() as conn:
            now_s = _now_iso()
            cur = conn.execute(
                "UPDATE economy_wallets SET balance = balance - ?, updated_at = ? WHERE discord_id = ? AND balance >= ?",
                (amount, now_s, str(from_id), amount),
            )
            if cur.rowcount != 1:
                row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (str(from_id),)).fetchone()
                cur_bal = int(row["balance"]) if row else 0
                return False, f"Bạn chỉ còn **{cur_bal:,} Ngân phiếu {COIN_ICON}**, không đủ để tặng **{amount:,} Ngân phiếu {COIN_ICON}**."
            conn.execute("UPDATE economy_wallets SET balance = balance + ?, updated_at = ? WHERE discord_id = ?", (amount, now_s, str(to_id)))
    return True, f"💸 **{from_name}** đã tặng **{amount:,} Ngân phiếu {COIN_ICON}** cho **{to_name}**!"


def get_inventory(discord_id: str) -> dict[str, int]:
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT item_id, qty FROM user_inventory WHERE discord_id = ? AND qty > 0",
                (uid,),
            ).fetchall()
            return {str(r["item_id"]): int(r["qty"]) for r in rows}


def add_inventory_item(discord_id: str, item_id: str, qty: int = 1) -> int:
    uid = str(discord_id)
    now_s = _now_iso()
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute(
                "SELECT qty FROM user_inventory WHERE discord_id = ? AND item_id = ?",
                (uid, item_id),
            ).fetchone()
            new_qty = max(0, (int(row["qty"]) if row else 0) + int(qty))
            if row:
                conn.execute(
                    "UPDATE user_inventory SET qty = ?, updated_at = ? WHERE discord_id = ? AND item_id = ?",
                    (new_qty, now_s, uid, item_id),
                )
            else:
                conn.execute(
                    "INSERT INTO user_inventory (discord_id, item_id, qty, updated_at) VALUES (?, ?, ?, ?)",
                    (uid, item_id, new_qty, now_s),
                )
            return new_qty


def _get_tool_bonus(inv: dict[str, int], kind: str) -> int:
    cfg = get_shop_items_config()
    bonus = 0
    charm_bonus = 0
    for sec in ("tools", "weapons", "axes"):
        for t in cfg.get(sec) or []:
            tid = str(t.get("id", ""))
            if inv.get(tid, 0) > 0:
                if t.get("kind") == "charm":
                    charm_bonus += int(t.get("bonus", 0))
                elif t.get("kind") == kind:
                    bonus = max(bonus, int(t.get("bonus", 0)))
    return bonus + charm_bonus


_RARITY_META: dict[str, tuple[str, str]] = {
    "trash": ("🗑️", "Rác"),
    "common": ("⬜", "Thường"),
    "rare": ("🟦", "Hiếm"),
    "epic": ("🟪", "Sử thi"),
    "legendary": ("🟨", "Huyền thoại"),
}


def _rarity_badge(item: dict[str, Any]) -> str:
    r = str(item.get("rarity", "common")).lower()
    ico, label = _RARITY_META.get(r, ("⬜", "Thường"))
    return f"{ico} {label}"


def _is_collectible(item: dict[str, Any]) -> bool:
    if "collectible" in item:
        return bool(item.get("collectible"))
    return str(item.get("rarity", "common")).lower() in ("rare", "epic", "legendary")


def record_collection_item(discord_id: str, category: str, item_id: str) -> tuple[bool, int]:
    """Lưu vật phẩm hiếm vào bộ sưu tập trưng bày vĩnh viễn. Trả về (is_new, found_count)."""
    uid = str(discord_id)
    cat = str(category).strip().lower()
    iid = str(item_id).strip()
    if not uid or not iid:
        return False, 0
    now_s = _now_iso()
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute(
                "SELECT found_count FROM member_collections WHERE discord_id = ? AND item_id = ?",
                (uid, iid),
            ).fetchone()
            if row:
                new_cnt = int(row["found_count"]) + 1
                conn.execute(
                    "UPDATE member_collections SET found_count = ?, category = ? WHERE discord_id = ? AND item_id = ?",
                    (new_cnt, cat, uid, iid),
                )
                return False, new_cnt
            conn.execute(
                "INSERT INTO member_collections (discord_id, category, item_id, first_found_at, found_count) VALUES (?, ?, ?, ?, 1)",
                (uid, cat, iid, now_s),
            )
            return True, 1


def get_member_collections(discord_id: str, category: str | None = None) -> dict[str, dict[str, Any]]:
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            if category:
                rows = conn.execute(
                    "SELECT category, item_id, first_found_at, found_count FROM member_collections WHERE discord_id = ? AND category = ?",
                    (uid, category.lower()),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT category, item_id, first_found_at, found_count FROM member_collections WHERE discord_id = ?",
                    (uid,),
                ).fetchall()
    return {
        str(r["item_id"]): {
            "category": str(r["category"]),
            "item_id": str(r["item_id"]),
            "first_found_at": str(r["first_found_at"]),
            "found_count": int(r["found_count"]),
        }
        for r in rows
    }


def _collection_catalog() -> dict[str, list[dict[str, Any]]]:
    cfg = get_shop_items_config()
    return {
        "fish": [x for x in (cfg.get("fish") or []) if _is_collectible(x)],
        "ores": [x for x in (cfg.get("ores") or []) if _is_collectible(x)],
        "forest": [x for x in (cfg.get("woods") or []) if _is_collectible(x)] + [
            x for x in (cfg.get("forest_finds") or []) if _is_collectible(x)
        ],
    }


def build_collection_embed(
    discord_id: str,
    display_name: str,
    category_filter: str = "",
    avatar_url: str = "",
):
    """Tạo Embed trưng bày bộ sưu tập cá hiếm, khoáng sản & sinh vật rừng."""
    catalog = _collection_catalog()
    owned = get_member_collections(str(discord_id))
    cat_alias = {
        "ca": "fish", "cá": "fish", "fish": "fish",
        "mo": "ores", "mỏ": "ores", "quang": "ores", "ore": "ores", "ores": "ores",
        "rung": "forest", "rừng": "forest", "cay": "forest", "cây": "forest", "forest": "forest",
    }
    target_cat = cat_alias.get((category_filter or "").strip().lower(), "")
    total_all = sum(len(v) for v in catalog.values())
    have_all = sum(1 for v in catalog.values() for it in v if it["id"] in owned)

    cat_titles = [
        ("fish", "🎣 Cá Hiếm & Thủy Sản Quý"),
        ("ores", "⛏️ Khoáng Sản & Cổ Vật"),
        ("forest", "🌲 Rừng Xanh — Chim, Thú, Ong, Lan & Gỗ Linh"),
    ]
    if target_cat:
        cat_titles = [ct for ct in cat_titles if ct[0] == target_cat]

    if discord is None or not hasattr(getattr(discord, "Embed", None), "add_field"):
        lines = [f"🏛️ Bộ Sưu Tập Trưng Bày của {display_name} ({have_all}/{total_all})"]
        for ckey, ctitle in cat_titles:
            items = catalog[ckey]
            c_have = sum(1 for it in items if it["id"] in owned)
            lines.append(f"\n{ctitle} ({c_have}/{len(items)})")
            for it in items:
                if it["id"] in owned:
                    cnt = owned[it["id"]]["found_count"]
                    lines.append(f"• {it['emoji']} {it['name']} ({_rarity_badge(it)}) ×{cnt}")
                else:
                    lines.append(f"• ❔ ??? ({_rarity_badge(it)})")
        return "\n".join(lines)[:1900]

    embed = discord.Embed(
        title=f"🏛️ Bộ Sưu Tập Trưng Bày — {str(display_name)[:120]}",
        description=(
            f"Tiến độ toàn bộ: **{have_all}/{total_all}** mẫu vật quý đã sưu tầm.\n"
            f"*(Vật phẩm đã trưng bày luôn được lưu vĩnh viễn kể cả khi bạn bán bản trùng bằng `sban`.)*"
        ),
        color=0x0EA5E9,
    )
    if avatar_url and (avatar_url.startswith("https://") or avatar_url.startswith("http://")):
        embed.set_thumbnail(url=avatar_url)

    for ckey, ctitle in cat_titles:
        items = catalog[ckey]
        c_have = sum(1 for it in items if it["id"] in owned)
        lines = []
        for it in items:
            if it["id"] in owned:
                cnt = owned[it["id"]]["found_count"]
                klabel = f" [{it['kind_label']}]" if it.get("kind_label") else ""
                lines.append(f"{it['emoji']} **{it['name']}**{klabel} — {_rarity_badge(it)} ×**{cnt}**")
            else:
                lines.append(f"❔ *Chưa khám phá* — {_rarity_badge(it)}")
        val = "\n".join(lines) if lines else "*(Trống)*"
        if len(val) > 1000:
            val = val[:995] + "…"
        embed.add_field(name=f"{ctitle} ({c_have}/{len(items)})", value=val, inline=False)

    embed.set_footer(text="Lọc: sbosuutam ca | sbosuutam mo | sbosuutam rung • Chơi: scauca • sdaomo • schatcay")
    return embed


def _roll_loot(pool: list[dict[str, Any]], bonus: int) -> dict[str, Any]:
    weighted: list[tuple[dict[str, Any], float]] = []
    for item in pool:
        rarity = str(item.get("rarity", "common")).lower()
        w = float(item.get("weight", 10))
        if rarity == "trash":
            w *= max(0.35, 1.0 - 0.18 * bonus)
        elif rarity == "rare":
            w *= (1.0 + 0.35 * bonus)
        elif rarity == "epic":
            w *= (1.0 + 0.55 * bonus)
        elif rarity == "legendary":
            w *= (1.0 + 0.85 * bonus)
        weighted.append((item, max(0.5, w)))
    total_w = sum(x[1] for x in weighted)
    r = random.uniform(0, total_w)
    cur = 0.0
    for item, w in weighted:
        cur += w
        if r <= cur:
            return item
    return pool[0]



# --- Shared DB helpers (strict 1-way DAG: community_core -> community_games -> community_features) ---
def _get_cooldown_remaining_db(discord_id: str, action: str) -> float:
    uid = str(discord_id)
    now_t = time.time()
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute(
                "SELECT ready_ts FROM game_cooldowns WHERE discord_id = ? AND action = ?",
                (uid, action),
            ).fetchone()
            if not row:
                return 0.0
            rem = float(row["ready_ts"]) - now_t
            return max(0.0, rem)


def _set_cooldown_db(discord_id: str, action: str, duration_sec: float) -> None:
    uid = str(discord_id)
    ready_ts = time.time() + float(duration_sec)
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO game_cooldowns (discord_id, action, ready_ts) VALUES (?, ?, ?) "
                "ON CONFLICT(discord_id, action) DO UPDATE SET ready_ts = excluded.ready_ts",
                (uid, action, ready_ts),
            )


def _try_acquire_cooldown_db(discord_id: str, action: str, duration_sec: float) -> float:
    """Kiểm tra và khóa cooldown nguyên tử trong SQLite. Trả về 0.0 nếu thành công, hoặc số giây phải chờ."""
    uid = str(discord_id)
    now_t = time.time()
    new_ready = now_t + float(duration_sec)
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute(
                "SELECT ready_ts FROM game_cooldowns WHERE discord_id = ? AND action = ?",
                (uid, action),
            ).fetchone()
            if row and float(row["ready_ts"]) > now_t:
                return float(row["ready_ts"]) - now_t
            conn.execute(
                "INSERT INTO game_cooldowns (discord_id, action, ready_ts) VALUES (?, ?, ?) "
                "ON CONFLICT(discord_id, action) DO UPDATE SET ready_ts = excluded.ready_ts",
                (uid, action, new_ready),
            )
            return 0.0


def _ensure_game_stats_locked(conn, uid: str, display_name: str = "") -> None:
    conn.execute(
        "INSERT OR IGNORE INTO game_stats (discord_id, display_name, updated_at) VALUES (?, ?, ?)",
        (uid, (display_name or uid)[:80], _now_iso()),
    )
    if display_name:
        conn.execute(
            "UPDATE game_stats SET display_name = ?, updated_at = ? WHERE discord_id = ?",
            (display_name[:80], _now_iso(), uid),
        )


def _bump_game_stat(discord_id: str, display_name: str = "", **deltas: int) -> None:
    uid = str(discord_id)
    allowed = {
        "fish_count", "mine_count", "hunt_count", "chop_count", "smelt_count",
        "taixiu_wins", "taixiu_losses", "total_won", "total_lost", "tickets",
    }
    updates = {k: int(v) for k, v in deltas.items() if k in allowed and int(v) != 0}
    if not updates:
        return
    with _DB_LOCK:
        with _connect() as conn:
            _ensure_game_stats_locked(conn, uid, display_name)
            sets = ", ".join(f"{k} = MAX(0, {k} + ?)" for k in updates)
            vals = list(updates.values()) + [_now_iso(), uid]
            conn.execute(f"UPDATE game_stats SET {sets}, updated_at = ? WHERE discord_id = ?", vals)



def record_tx(discord_id: str, tx_type: str, amount: int, balance_after: int, note: str = "") -> None:
    uid = str(discord_id)
    with _DB_LOCK:
        try:
            with _connect() as conn:
                conn.execute(
                    "INSERT INTO game_transactions (discord_id, tx_type, amount, balance_after, note, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (uid, str(tx_type)[:24], int(amount), int(balance_after), str(note)[:120], _now_iso()),
                )
        # Ghi log giao dịch là phụ trợ: lỗi DB *hoặc* dữ liệu không hợp lệ
        # (int()/json) không được làm hỏng lượt chơi như hành vi cũ.
        except DB_ERRORS + (ValueError, TypeError) as tx_err:
            _log.info("%s", f'[GAME-DB] Lỗi ghi game_transactions: {tx_err}')



def _mark_daily_quest(discord_id: str, field: str) -> None:
    if field not in ("fish_done", "mine_done", "hunt_done", "chop_done", "bet_done"):
        return
    uid = str(discord_id)
    day = _today_vn()
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO game_quests_daily (discord_id, date_str) VALUES (?, ?)",
                (uid, day),
            )
            conn.execute(
                f"UPDATE game_quests_daily SET {field} = 1 WHERE discord_id = ? AND date_str = ?",
                (uid, day),
            )



def do_fishing(discord_id: str, display_name: str = "") -> tuple[bool, str]:
    uid = str(discord_id)
    fish_pool = get_shop_items_config().get("fish") or []
    if not fish_pool:
        return False, "Chưa cấu hình danh sách cá trong `data/shop_items.json`."
    rem = _try_acquire_cooldown_db(uid, "fish", _FISH_COOLDOWN_SEC)
    if rem > 0:
        wait_txt = _format_wait_time(rem)
        return False, f"⏳ **{display_name or 'Bạn'}**, bạn vừa câu cá rồi! Vui lòng chờ **{wait_txt}** nữa mới quăng cần tiếp nhé."
    inv = get_inventory(uid)
    bonus = _get_tool_bonus(inv, "rod")
    caught = _roll_loot(fish_pool, bonus)
    _bump_game_stat(uid, display_name, fish_count=1)
    _mark_daily_quest(uid, "fish_done")
    rarity = str(caught.get("rarity", "common")).lower()
    if rarity == "trash":
        return True, f"<@{uid}> kéo cần trúng {caught['emoji']} **{caught['name']}**!"
    add_inventory_item(uid, caught["id"], 1)
    col_note = ""
    if _is_collectible(caught):
        is_new, _ = record_collection_item(uid, "fish", caught["id"])
        col_note = "\n🏛️ **MỚI!** Đã trưng bày vào Bộ Sưu Tập!" if is_new else ""
    return True, f"<@{uid}> đã câu được **1** {caught['emoji']} **{caught['name']}**!{col_note}"


def do_mining(discord_id: str, display_name: str = "") -> tuple[bool, str]:
    uid = str(discord_id)
    ore_pool = get_shop_items_config().get("ores") or []
    if not ore_pool:
        return False, "Chưa cấu hình danh sách quặng trong `data/shop_items.json`."
    rem = _try_acquire_cooldown_db(uid, "mine", _MINE_COOLDOWN_SEC)
    if rem > 0:
        wait_txt = _format_wait_time(rem)
        return False, f"⏳ **{display_name or 'Bạn'}**, bạn vừa đào mỏ rồi! Vui lòng chờ **{wait_txt}** nữa mới vung cuốc tiếp nhé."
    inv = get_inventory(uid)
    bonus = _get_tool_bonus(inv, "pickaxe")
    mined = _roll_loot(ore_pool, bonus)
    _bump_game_stat(uid, display_name, mine_count=1)
    _mark_daily_quest(uid, "mine_done")
    rarity = str(mined.get("rarity", "common")).lower()
    if rarity == "trash":
        return True, f"<@{uid}> đào trúng {mined['emoji']} **{mined['name']}**!"
    add_inventory_item(uid, mined["id"], 1)
    col_note = ""
    if _is_collectible(mined):
        is_new, _ = record_collection_item(uid, "ores", mined["id"])
        col_note = "\n🏛️ **MỚI!** Đã trưng bày vào Bộ Sưu Tập!" if is_new else ""
    return True, f"<@{uid}> đã đào được **1** {mined['emoji']} **{mined['name']}**!{col_note}"


def buy_item(discord_id: str, display_name: str, item_id: str, qty: int = 1) -> tuple[bool, str]:
    if qty <= 0:
        return False, "Số lượng phải lớn hơn 0."
    if qty > 1000:
        return False, "⚠️ Số lượng mua mỗi lần tối đa là **1.000** vật phẩm."
    section, item = _find_shop_item(item_id)
    if section not in _BUYABLE_SECTIONS or item is None:
        return False, f"Không tìm thấy vật phẩm bán `{item_id}` trong cửa hàng. Gõ `scuahang` để xem mã."
    uid = str(discord_id)
    unit_price = int(item["price"])
    if unit_price <= 0:
        return False, "Giá vật phẩm không hợp lệ."
    total_cost = unit_price * qty
    get_or_create_wallet(uid, display_name)
    now_s = _now_iso()
    with _DB_LOCK:
        with _connect() as conn:
            cur = conn.execute(
                "UPDATE economy_wallets SET balance = balance - ?, display_name = COALESCE(NULLIF(?, ''), display_name), updated_at = ? "
                "WHERE discord_id = ? AND balance >= ?",
                (total_cost, (display_name or "")[:80], now_s, uid, total_cost),
            )
            if cur.rowcount != 1:
                row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                cur_bal = int(row["balance"]) if row else 0
                return False, f"Bạn chỉ có **{cur_bal:,} Ngân phiếu {COIN_ICON}**, cần **{total_cost:,} Ngân phiếu {COIN_ICON}** để mua **{item['name']}** x{qty}."
            inv_row = conn.execute(
                "SELECT qty FROM user_inventory WHERE discord_id = ? AND item_id = ?",
                (uid, item["id"]),
            ).fetchone()
            new_qty = (int(inv_row["qty"]) if inv_row else 0) + qty
            if inv_row:
                conn.execute(
                    "UPDATE user_inventory SET qty = ?, updated_at = ? WHERE discord_id = ? AND item_id = ?",
                    (new_qty, now_s, uid, item["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO user_inventory (discord_id, item_id, qty, updated_at) VALUES (?, ?, ?, ?)",
                    (uid, item["id"], new_qty, now_s),
                )
            bal_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_bal = int(bal_row["balance"]) if bal_row else 0
    record_tx(uid, "buy", -total_cost, new_bal, f"Mua {item['name']} x{qty}")
    return True, (
        f"🛍️ **{display_name}** đã mua {item['emoji']} **{item['name']}** x{qty} với giá **{total_cost:,} Ngân phiếu {COIN_ICON}**! "
        f"Số dư còn: **{new_bal:,} Ngân phiếu {COIN_ICON}** | Sở hữu: **x{new_qty}**"
    )


def sell_item(discord_id: str, display_name: str, item_id: str, qty: int | None = None) -> tuple[bool, str]:
    uid = str(discord_id)
    target = (item_id or "").strip().lower()
    get_or_create_wallet(uid, display_name)
    now_s = _now_iso()
    if target in ("all", "tatca", "hết", "het"):
        cfg = get_shop_items_config()
        sellable = {str(x["id"]).lower(): x for sec in _SELLABLE_SECTIONS for x in (cfg.get(sec) or [])}
        with _DB_LOCK:
            with _connect() as conn:
                rows = conn.execute(
                    "SELECT item_id, qty FROM user_inventory WHERE discord_id = ? AND qty > 0",
                    (uid,),
                ).fetchall()
                total_earn = 0
                sold_parts = []
                for r in rows:
                    iid = str(r["item_id"])
                    have_q = int(r["qty"])
                    if iid.lower() in sellable and have_q > 0:
                        meta = sellable[iid.lower()]
                        price = max(0, int(meta["sell_price"]))
                        cur = conn.execute(
                            "UPDATE user_inventory SET qty = qty - ?, updated_at = ? WHERE discord_id = ? AND item_id = ? AND qty >= ?",
                            (have_q, now_s, uid, iid, have_q),
                        )
                        if cur.rowcount == 1:
                            total_earn += price * have_q
                            sold_parts.append(f"{meta['emoji']}{have_q}")
                if total_earn <= 0:
                    return False, "Túi đồ của bạn không có cá hoặc quặng nào để bán!"
                conn.execute(
                    "UPDATE economy_wallets SET balance = balance + ?, display_name = COALESCE(NULLIF(?, ''), display_name), updated_at = ? WHERE discord_id = ?",
                    (total_earn, (display_name or "")[:80], now_s, uid),
                )
                bal_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                new_bal = int(bal_row["balance"]) if bal_row else total_earn
        record_tx(uid, "sell", total_earn, new_bal, f"Bán hết ({' '.join(sold_parts)})")
        return True, f"🏷️ **{display_name}** đã bán hết ({' '.join(sold_parts)}) thu về **+{total_earn:,} Ngân phiếu {COIN_ICON}**! Số dư mới: **{new_bal:,} Ngân phiếu {COIN_ICON}**."

    section, item = _find_shop_item(target)
    if section not in _SELLABLE_SECTIONS or item is None:
        return False, f"Vật phẩm `{item_id}` không nằm trong danh sách thu mua. Gõ `stui` hoặc `sban all`."
    price = max(0, int(item["sell_price"]))
    if str(item.get("rarity", "")).lower() == "trash" or price <= 0:
        return False, f"🗑️ **{item['name']}** là rác (0 Ngân phiếu), cửa hàng không thu mua."
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute(
                "SELECT qty FROM user_inventory WHERE discord_id = ? AND item_id = ?",
                (uid, item["id"]),
            ).fetchone()
            have = int(row["qty"]) if row else 0
            if have <= 0:
                return False, f"Bạn chưa có {item['emoji']} **{item['name']}** nào trong túi."
            sell_q = have if (qty is None or qty <= 0) else min(have, qty)
            cur = conn.execute(
                "UPDATE user_inventory SET qty = qty - ?, updated_at = ? WHERE discord_id = ? AND item_id = ? AND qty >= ?",
                (sell_q, now_s, uid, item["id"], sell_q),
            )
            if cur.rowcount != 1:
                return False, f"Không đủ số lượng {item['emoji']} **{item['name']}** để bán."
            earn = price * sell_q
            conn.execute(
                "UPDATE economy_wallets SET balance = balance + ?, display_name = COALESCE(NULLIF(?, ''), display_name), updated_at = ? WHERE discord_id = ?",
                (earn, (display_name or "")[:80], now_s, uid),
            )
            bal_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_bal = int(bal_row["balance"]) if bal_row else earn
    record_tx(uid, "sell", earn, new_bal, f"Bán {item['name']} x{sell_q}")
    return True, f"🏷️ **{display_name}** đã bán {item['emoji']} **{item['name']}** x{sell_q} nhận **+{earn:,} Ngân phiếu {COIN_ICON}**! Số dư: **{new_bal:,} Ngân phiếu {COIN_ICON}**."




# Hằng số ngân hàng (tương thích ngược cho community_bank & community_features)
_BANK_DEPOSIT_RATE = 0.02   # Lãi gửi tiết kiệm: 2%/ngày (lãi kép)
_BANK_LOAN_RATE = 0.05      # Lãi vay: 5%/ngày (lãi kép)
_BANK_MAX_LOAN = 1000       # Hạn mức vay tối đa: 1.000 xu
_SEC_PER_DAY = 86400.0
