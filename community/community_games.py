"""community_games.py — Mini-game mở rộng, BXH, nhiệm vụ ngày & hồ sơ (tách từ community_features.py)."""
from shared.logger_setup import get_logger
from shared.errors import DB_ERRORS
_log = get_logger("community_games")

import json
import random
import string
import time
from datetime import datetime
from typing import Any

from shared.config import get_shop_items_config
from shared.currency import MAX_TOKEN_AMOUNT
from shared.game_constants import gen_short_id
from services.db_core import _DB_LOCK, _connect
from community.community_activity import _resolve_tier_for_level, get_user_activity
from economy.community_bank import get_bank_status
from economy.economy_plus import XU_ICON, add_currency
from community.community_core import (
    COIN_ICON,
    TAIXIU_SUM_MULTIPLIERS,
    _CHOP_COOLDOWN_SEC,
    _FISH_COOLDOWN_SEC,
    _HUNT_COOLDOWN_SEC,
    _MINE_COOLDOWN_SEC,
    _SELLABLE_SECTIONS,
    _TAIXIU_MAX_BET,
    _VN_TZ,
    _bump_game_stat,
    _ensure_game_stats_locked,
    _find_shop_item,
    _format_wait_time,
    _get_cooldown_remaining_db,
    _get_tool_bonus,
    _is_collectible,
    _mark_daily_quest,
    _now_iso,
    _rarity_badge,
    _roll_loot,
    _set_cooldown_db,
    _today_vn,
    _try_acquire_cooldown_db,
    add_coins,
    add_inventory_item,
    get_inventory,
    get_member_collections,
    get_or_create_wallet,
    record_collection_item,
    record_tx,
)

# ==============================================================================
# 1B. MỞ RỘNG TRÒ CHƠI: STATS, GIAO DỊCH, COOLDOWN, SĂN THÚ, CHẶT CÂY, LUYỆN KIM
# ==============================================================================
def _gen_round_id() -> str:
    return gen_short_id()


def _parse_bet_token(raw: str) -> int | None:
    s = (raw or "").strip().lower().replace(",", "").replace(".", "").replace(" ", "")
    if not s:
        return None
    mult = 1
    if s.endswith("k"):
        mult = 1_000
        s = s[:-1]
    elif s.endswith("m"):
        mult = 1_000_000
        s = s[:-1]
    if not s.isdigit():
        return None
    val = int(s) * mult
    return val if 0 < val <= MAX_TOKEN_AMOUNT else None


def calc_taixiu_payout(pick: str, amount: int, total: int) -> int:
    """Tính tổng tiền trả thưởng Tài Xỉu (đã gồm tiền gốc; trả 0 nếu thua)."""
    amt = int(amount)
    tot = int(total)
    pk = (pick or "").strip().lower()
    if amt <= 0 or tot < 3 or tot > 18:
        return 0
    if pk == "tai":
        return amt * 2 if tot >= 11 else 0
    if pk == "xiu":
        return amt * 2 if tot <= 10 else 0
    if pk == "chan":
        return amt * 2 if tot % 2 == 0 else 0
    if pk == "le":
        return amt * 2 if tot % 2 == 1 else 0
    if pk.isdigit():
        target = int(pk)
        if target in TAIXIU_SUM_MULTIPLIERS and tot == target:
            return amt * TAIXIU_SUM_MULTIPLIERS[target]
    return 0


def _pick_label(pick: str) -> str:
    pk = (pick or "").strip().lower()
    if pk == "tai":
        return "Tài (11-18)"
    if pk == "xiu":
        return "Xỉu (3-10)"
    if pk == "chan":
        return "Chẵn"
    if pk == "le":
        return "Lẻ"
    if pk.isdigit() and int(pk) in TAIXIU_SUM_MULTIPLIERS:
        return f"Tổng {pk} (x{TAIXIU_SUM_MULTIPLIERS[int(pk)]})"
    return pk


def _normalize_taixiu_pick(raw: str) -> str | None:
    s = (raw or "").strip().lower()
    if s in ("tai", "tài", "t"):
        return "tai"
    if s in ("xiu", "xỉu", "x"):
        return "xiu"
    if s in ("chan", "chẵn", "c"):
        return "chan"
    if s in ("le", "lẻ", "l"):
        return "le"
    if s.isdigit() and int(s) in TAIXIU_SUM_MULTIPLIERS:
        return str(int(s))
    return None


def get_game_stats(discord_id: str, display_name: str = "") -> dict[str, Any]:
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            _ensure_game_stats_locked(conn, uid, display_name)
            row = conn.execute("SELECT * FROM game_stats WHERE discord_id = ?", (uid,)).fetchone()
            return dict(row) if row else {}


def set_user_bio(discord_id: str, display_name: str, bio_text: str) -> tuple[bool, str]:
    uid = str(discord_id)
    clean_bio = (bio_text or "").strip()[:160]
    if not clean_bio:
        return False, "⚠️ Cú pháp: `sbio <nội_dung_giới_thiệu>` (tối đa 160 ký tự)."
    with _DB_LOCK:
        with _connect() as conn:
            _ensure_game_stats_locked(conn, uid, display_name)
            conn.execute(
                "UPDATE game_stats SET bio = ?, updated_at = ? WHERE discord_id = ?",
                (clean_bio, _now_iso(), uid),
            )
    return True, f"📝 Đã cập nhật giới thiệu hồ sơ của **{display_name}**: *{clean_bio}*"


def get_tx_history(discord_id: str, limit: int = 10) -> list[dict[str, Any]]:
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT tx_type, amount, balance_after, note, created_at "
                "FROM game_transactions WHERE discord_id = ? ORDER BY id DESC LIMIT ?",
                (uid, max(1, min(25, int(limit)))),
            ).fetchall()
            return [dict(r) for r in rows]


def get_game_prefs(discord_id: str) -> dict[str, Any]:
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute("SELECT * FROM user_game_prefs WHERE discord_id = ?", (uid,)).fetchone()
            if not row:
                return {
                    "discord_id": uid,
                    "quick_bet_amount": 50,
                    "presets": [50, 100, 250, 500, 1000],
                    "all_games_enabled": True,
                    "taixiu_enabled": True,
                }
            try:
                presets = [int(x) for x in json.loads(row["presets_json"] or "[]") if int(x) > 0][:5]
            except (ValueError, TypeError):
                presets = [50, 100, 250, 500, 1000]
            if not presets:
                presets = [50, 100, 250, 500, 1000]
            return {
                "discord_id": uid,
                "quick_bet_amount": int(row["quick_bet_amount"] or 50),
                "presets": presets,
                "all_games_enabled": bool(row["all_games_enabled"]),
                "taixiu_enabled": bool(row["taixiu_enabled"]),
            }


def save_game_prefs(
    discord_id: str,
    quick_bet_amount: int | None = None,
    presets: list[int] | None = None,
    all_games_enabled: bool | None = None,
    taixiu_enabled: bool | None = None,
) -> dict[str, Any]:
    uid = str(discord_id)
    cur = get_game_prefs(uid)
    new_amt = int(quick_bet_amount) if quick_bet_amount is not None else cur["quick_bet_amount"]
    new_amt = max(1, min(_TAIXIU_MAX_BET, new_amt))
    new_presets = [max(1, min(_TAIXIU_MAX_BET, int(x))) for x in (presets if presets is not None else cur["presets"])][:5]
    new_all = 1 if (cur["all_games_enabled"] if all_games_enabled is None else all_games_enabled) else 0
    new_tx = 1 if (cur["taixiu_enabled"] if taixiu_enabled is None else taixiu_enabled) else 0
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO user_game_prefs (discord_id, quick_bet_amount, presets_json, all_games_enabled, taixiu_enabled, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(discord_id) DO UPDATE SET "
                "quick_bet_amount = excluded.quick_bet_amount, "
                "presets_json = excluded.presets_json, "
                "all_games_enabled = excluded.all_games_enabled, "
                "taixiu_enabled = excluded.taixiu_enabled, "
                "updated_at = excluded.updated_at",
                (uid, new_amt, json.dumps(new_presets), new_all, new_tx, _now_iso()),
            )
    return {
        "discord_id": uid,
        "quick_bet_amount": new_amt,
        "presets": new_presets,
        "all_games_enabled": bool(new_all),
        "taixiu_enabled": bool(new_tx),
    }


def _render_quick_bet_panel(prefs: dict[str, Any]) -> str:
    amt = int(prefs.get("quick_bet_amount", 50))
    all_on = "BẬT" if prefs.get("all_games_enabled", True) else "TẮT"
    tx_on = "BẬT" if prefs.get("taixiu_enabled", True) else "TẮT"
    return (
        "⚡ **Đặt Cược Nhanh — Tài Xỉu**\n"
        "Chọn mức cược lối tắt để dùng ngay khi bấm nút trên bảng Tài Xỉu!\n"
        f"• Mức cược hiện tại: **{amt:,} Ngân phiếu {COIN_ICON}**\n"
        f"• Chế độ **Tất Cả Game**: **{all_on}** • **Tài Xỉu**: **{tx_on}**\n"
        f"• Giới hạn cược: **1 – {_TAIXIU_MAX_BET:,} Ngân phiếu {COIN_ICON}**"
    )


def save_game_round(
    round_id: str,
    channel_id: int,
    dice: list[int],
    total: int,
    result_summary: str,
    bets: dict[str, Any],
) -> None:
    with _DB_LOCK:
        try:
            with _connect() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO game_rounds (round_id, game_type, channel_id, result_summary, dice_json, total, bets_json, created_at) "
                    "VALUES (?, 'taixiu', ?, ?, ?, ?, ?, ?)",
                    (round_id, str(channel_id), result_summary, json.dumps(dice), int(total), json.dumps(bets, ensure_ascii=False), _now_iso()),
                )
        # Lưu lịch sử ván là phụ trợ: không để lỗi DB/dữ liệu chặn kết quả ván.
        except DB_ERRORS + (ValueError, TypeError) as rd_err:
            _log.info("%s", f'[GAME-DB] Lỗi lưu game_rounds: {rd_err}')


def get_round_info(round_id: str) -> dict[str, Any] | None:
    rid = (round_id or "").strip().lower()
    if not rid:
        return None
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute("SELECT * FROM game_rounds WHERE LOWER(round_id) = ?", (rid,)).fetchone()
            return dict(row) if row else None


def get_daily_quests(discord_id: str) -> dict[str, Any]:
    uid = str(discord_id)
    day = _today_vn()
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute("INSERT OR IGNORE INTO game_quests_daily (discord_id, date_str) VALUES (?, ?)", (uid, day))
            row = conn.execute(
                "SELECT * FROM game_quests_daily WHERE discord_id = ? AND date_str = ?",
                (uid, day),
            ).fetchone()
            d = dict(row) if row else {
                "fish_done": 0, "mine_done": 0, "hunt_done": 0, "chop_done": 0, "bet_done": 0, "claimed": 0
            }
    done_count = sum(int(d.get(k, 0) > 0) for k in ("fish_done", "mine_done", "hunt_done", "chop_done", "bet_done"))
    d["done_count"] = done_count
    d["target_count"] = 3
    return d


def claim_daily_quest_reward(discord_id: str, display_name: str = "") -> tuple[bool, str]:
    uid = str(discord_id)
    day = _today_vn()
    q = get_daily_quests(uid)
    if q.get("claimed"):
        return False, "⏰ Hôm nay bạn đã nhận thưởng nhiệm vụ ngày rồi!"
    if int(q.get("done_count", 0)) < 3:
        return False, f"📋 Bạn mới hoàn thành **{q['done_count']}/3** hoạt động hôm nay (Câu cá / Đào mỏ / Săn thú / Chặt cây / Cược Tài Xỉu)."
    with _DB_LOCK:
        with _connect() as conn:
            cur = conn.execute(
                "UPDATE game_quests_daily SET claimed = 1 WHERE discord_id = ? AND date_str = ? AND claimed = 0",
                (uid, day),
            )
            if cur.rowcount != 1:
                return False, "⏰ Hôm nay bạn đã nhận thưởng nhiệm vụ ngày rồi!"
    new_bal = add_coins(uid, 150, display_name)
    # Xu phải cộng vào ĐÚNG cột ví (economy_wallets.tickets) mà lệnh tiêu (atomic_spend_currency)
    # đọc; trước đây chỉ cộng game_stats.tickets nên hiển thị "+1 Xu" nhưng `sdve` báo 0 Xu.
    add_currency(uid, display_name, "xu", 1)
    record_tx(uid, "quest", 150, new_bal, "Thưởng nhiệm vụ ngày (+1 Xu)")
    return True, f"🎉 **{display_name}** hoàn thành nhiệm vụ ngày! Nhận **+150 Ngân phiếu {COIN_ICON}** và **+1 Xu {XU_ICON}** → Tổng: **{new_bal:,} Ngân phiếu {COIN_ICON}**."


def _has_weapon(inv: dict[str, int]) -> bool:
    cfg = get_shop_items_config()
    return any(inv.get(str(w.get("id", "")), 0) > 0 for w in (cfg.get("weapons") or []))


def do_hunting(discord_id: str, display_name: str = "") -> tuple[bool, str]:
    uid = str(discord_id)
    inv = get_inventory(uid)
    if not _has_weapon(inv):
        return False, "⚔️ Bạn chưa có vũ khí để đi săn! Hãy mua một thanh kiếm bằng `smua kiem_go` (xem danh sách bằng `svukhi`)."
    beast_pool = get_shop_items_config().get("beasts") or []
    if not beast_pool:
        return False, "Chưa cấu hình danh sách thú săn trong `data/shop_items.json`."
    rem = _try_acquire_cooldown_db(uid, "hunt", _HUNT_COOLDOWN_SEC)
    if rem > 0:
        return False, f"⏳ **{display_name or 'Bạn'}**, bạn vừa đi săn rồi! Vui lòng chờ **{_format_wait_time(rem)}** nữa nhé."
    bonus = _get_tool_bonus(inv, "weapon")
    caught = _roll_loot(beast_pool, bonus)
    add_inventory_item(uid, caught["id"], 1)
    _bump_game_stat(uid, display_name, hunt_count=1)
    _mark_daily_quest(uid, "hunt_done")
    return True, f"<@{uid}> đã săn được **1** {caught['emoji']} **{caught['name']}**!"


def do_logging(discord_id: str, display_name: str = "") -> tuple[bool, str]:
    uid = str(discord_id)
    wood_pool = get_shop_items_config().get("woods") or []
    if not wood_pool:
        return False, "Chưa cấu hình danh sách gỗ trong `data/shop_items.json`."
    rem = _try_acquire_cooldown_db(uid, "chop", _CHOP_COOLDOWN_SEC)
    if rem > 0:
        return False, f"⏳ **{display_name or 'Bạn'}**, bạn vừa chặt cây rồi! Vui lòng chờ **{_format_wait_time(rem)}** nữa nhé."
    inv = get_inventory(uid)
    bonus = _get_tool_bonus(inv, "axe")
    chopped = _roll_loot(wood_pool, bonus)
    _bump_game_stat(uid, display_name, chop_count=1)
    _mark_daily_quest(uid, "chop_done")
    rarity = str(chopped.get("rarity", "common")).lower()
    parts = []
    if rarity == "trash":
        parts.append(f"<@{uid}> chặt trúng {chopped['emoji']} **{chopped['name']}**!")
    else:
        add_inventory_item(uid, chopped["id"], 1)
        wood_col = ""
        if _is_collectible(chopped):
            is_new_w, _ = record_collection_item(uid, "forest", chopped["id"])
            wood_col = "\n🏛️ **MỚI!** Đã trưng bày vào Bộ Sưu Tập!" if is_new_w else ""
        parts.append(f"<@{uid}> đã đốn được **1** {chopped['emoji']} **{chopped['name']}**!{wood_col}")

    # Cơ hội ngẫu nhiên phát hiện chim, thú, ong, hoa lan, bướm, thảo dược khi chặt cây
    forest_pool = get_shop_items_config().get("forest_finds") or []
    find_chance = min(0.55, 0.38 + 0.05 * bonus)
    if forest_pool and random.random() < find_chance:
        found = _roll_loot(forest_pool, bonus)
        add_inventory_item(uid, found["id"], 1)
        is_new_f, _ = record_collection_item(uid, "forest", found["id"])
        f_col = "\n🏛️ **MỚI!** Đã trưng bày vào Bộ Sưu Tập!" if is_new_f else ""
        parts.append(f"🌿 **Bất ngờ trong tán cây!** Bạn thu thập được {found['emoji']} **{found['name']}**!{f_col}")
    return True, "\n".join(parts)


def do_smelting(discord_id: str, display_name: str, target_raw: str = "") -> tuple[bool, str]:
    uid = str(discord_id)
    ingots = get_shop_items_config().get("ingots") or []
    if not ingots:
        return False, "Chưa cấu hình công thức luyện kim trong `data/shop_items.json`."
    key = (target_raw or "").strip().lower()
    alias_map = {"sat": "thoi_sat", "sắt": "thoi_sat", "bac": "thoi_bac", "bạc": "thoi_bac", "vang": "thoi_vang", "vàng": "thoi_vang"}
    resolved = alias_map.get(key, key)
    if not resolved:
        lines = ["🔥 **LÒ LUYỆN KIM (Cú pháp: `sluyenkim <sat|bac|vang>`):**"]
        for ing in ingots:
            _, src_meta = _find_shop_item(ing["recipe_from"])
            src_name = src_meta["name"] if src_meta else ing["recipe_from"]
            lines.append(f"• {ing['emoji']} **{ing['name']}** (`{ing['id']}`): **{ing['recipe_qty']} {src_name}** → bán **{ing['sell_price']} Ngân phiếu {COIN_ICON}**")
        return False, "\n".join(lines)
    ing_meta = next((x for x in ingots if str(x["id"]).lower() == resolved), None)
    if not ing_meta:
        return False, "⚠️ Không tìm thấy công thức. Thử: `sluyenkim sat`, `sluyenkim bac`, hoặc `sluyenkim vang`."
    src_id = str(ing_meta["recipe_from"])
    need_q = int(ing_meta["recipe_qty"])
    now_s = _now_iso()
    with _DB_LOCK:
        with _connect() as conn:
            cur = conn.execute(
                "UPDATE user_inventory SET qty = qty - ?, updated_at = ? WHERE discord_id = ? AND item_id = ? AND qty >= ?",
                (need_q, now_s, uid, src_id, need_q),
            )
            if cur.rowcount != 1:
                row = conn.execute("SELECT qty FROM user_inventory WHERE discord_id = ? AND item_id = ?", (uid, src_id)).fetchone()
                have = int(row["qty"]) if row else 0
                return False, f"⚠️ Bạn cần **{need_q}** `{src_id}` để luyện **{ing_meta['name']}** (đang có: **{have}**)."
            out_row = conn.execute("SELECT qty FROM user_inventory WHERE discord_id = ? AND item_id = ?", (uid, ing_meta["id"])).fetchone()
            new_q = (int(out_row["qty"]) if out_row else 0) + 1
            if out_row:
                conn.execute(
                    "UPDATE user_inventory SET qty = ?, updated_at = ? WHERE discord_id = ? AND item_id = ?",
                    (new_q, now_s, uid, ing_meta["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO user_inventory (discord_id, item_id, qty, updated_at) VALUES (?, ?, ?, ?)",
                    (uid, ing_meta["id"], new_q, now_s),
                )
    _bump_game_stat(uid, display_name, smelt_count=1)
    return True, f"🔥 **{display_name}** luyện kim thành công! Nhận **1** {ing_meta['emoji']} **{ing_meta['name']}**!"


def sell_category(discord_id: str, display_name: str, section_name: str) -> tuple[bool, str]:
    uid = str(discord_id)
    cfg = get_shop_items_config()
    sec_list = [section_name] if isinstance(section_name, str) else list(section_name)
    sellable = {str(x["id"]).lower(): x for s in sec_list for x in (cfg.get(s) or [])}
    if not sellable:
        return False, "Không có vật phẩm nào trong danh mục này để bán."
    get_or_create_wallet(uid, display_name)
    now_s = _now_iso()
    total_earn = 0
    sold_parts = []
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute("SELECT item_id, qty FROM user_inventory WHERE discord_id = ? AND qty > 0", (uid,)).fetchall()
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
                return False, "Túi đồ của bạn không có vật phẩm thuộc danh mục này để bán!"
            conn.execute(
                "UPDATE economy_wallets SET balance = balance + ?, display_name = COALESCE(NULLIF(?, ''), display_name), updated_at = ? WHERE discord_id = ?",
                (total_earn, (display_name or "")[:80], now_s, uid),
            )
            bal_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_bal = int(bal_row["balance"]) if bal_row else total_earn
    record_tx(uid, "sell", total_earn, new_bal, f"Bán nhanh ({' '.join(sold_parts)})")
    return True, f"🏷️ **{display_name}** đã bán ({' '.join(sold_parts)}) thu về **+{total_earn:,} Ngân phiếu {COIN_ICON}**! Số dư mới: **{new_bal:,} Ngân phiếu {COIN_ICON}**."


def get_cooldowns_status(discord_id: str, display_name: str = "") -> str:
    uid = str(discord_id)
    w = get_or_create_wallet(uid, display_name)
    daily_txt = "✅ Sẵn sàng" if w.get("last_daily_date") != _today_vn() else "⏰ Đã nhận hôm nay"
    items = [
        ("🎁 Điểm danh (`sdiemdanh`)", daily_txt),
    ]
    for label, action in (
        ("🎣 Câu cá (`scauca`)", "fish"),
        ("⛏️ Đào mỏ (`sdaomo`)", "mine"),
        ("🏹 Săn thú (`ssanthu`)", "hunt"),
        ("🪓 Chặt cây (`schatcay`)", "chop"),
        ("💼 Làm việc (`swork`)", "work"),
    ):
        rem = _get_cooldown_remaining_db(uid, action)
        items.append((label, "✅ Sẵn sàng" if rem <= 0 else f"⏳ còn **{_format_wait_time(rem)}**"))
    return f"⏱️ **Thời gian hồi của {display_name or uid}:**\n" + "\n".join(f"• {k}: {v}" for k, v in items)

def get_leaderboard_by_type(board_type: str, limit: int = 10) -> tuple[str, list[tuple[str, str]]]:
    lim = max(1, min(20, int(limit)))
    with _DB_LOCK:
        with _connect() as conn:
            if board_type == "streak":
                rows = conn.execute(
                    "SELECT display_name, streak AS val FROM economy_wallets WHERE streak > 0 ORDER BY streak DESC, balance DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return "🔥 **BXH Chuỗi Điểm Danh (Streak):**", [(r["display_name"], f"**{int(r['val'])} ngày**") for r in rows]
            if board_type == "fish":
                rows = conn.execute(
                    "SELECT display_name, fish_count AS val FROM game_stats WHERE fish_count > 0 ORDER BY fish_count DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return "🎣 **BXH Cần Thủ (Lượt câu cá):**", [(r["display_name"], f"**{int(r['val'])} lượt**") for r in rows]
            if board_type == "hunt":
                rows = conn.execute(
                    "SELECT display_name, hunt_count AS val FROM game_stats WHERE hunt_count > 0 ORDER BY hunt_count DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return "🏹 **BXH Thợ Săn (Lượt săn thú):**", [(r["display_name"], f"**{int(r['val'])} lượt**") for r in rows]
            if board_type == "chop":
                rows = conn.execute(
                    "SELECT display_name, chop_count AS val FROM game_stats WHERE chop_count > 0 ORDER BY chop_count DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return "🪓 **BXH Tiều Phu (Lượt chặt cây):**", [(r["display_name"], f"**{int(r['val'])} lượt**") for r in rows]
            if board_type == "xu":
                rows = conn.execute(
                    "SELECT display_name, tickets AS val FROM game_stats WHERE tickets > 0 ORDER BY tickets DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return f"{XU_ICON} **BXH Xu Sự Kiện:**", [(r["display_name"], f"**{int(r['val'])} Xu**") for r in rows]
            rows = conn.execute(
                "SELECT display_name, balance AS val FROM economy_wallets ORDER BY balance DESC LIMIT ?",
                (lim,),
            ).fetchall()
            return "🏆 **BXH Phú Hộ Giải Trí Đường:**", [(r["display_name"], f"**{int(r['val']):,} Ngân phiếu {COIN_ICON}**") for r in rows]


def get_user_rank_place(discord_id: str, display_name: str = "") -> str:
    uid = str(discord_id)
    w = get_or_create_wallet(uid, display_name)
    st = get_game_stats(uid, display_name)
    with _DB_LOCK:
        with _connect() as conn:
            xu_r = conn.execute("SELECT COUNT(*) + 1 AS rk FROM economy_wallets WHERE balance > ?", (int(w["balance"]),)).fetchone()["rk"]
            st_r = conn.execute("SELECT COUNT(*) + 1 AS rk FROM economy_wallets WHERE streak > ?", (int(w["streak"]),)).fetchone()["rk"]
            fi_r = conn.execute("SELECT COUNT(*) + 1 AS rk FROM game_stats WHERE fish_count > ?", (int(st.get("fish_count", 0)),)).fetchone()["rk"]
            hu_r = conn.execute("SELECT COUNT(*) + 1 AS rk FROM game_stats WHERE hunt_count > ?", (int(st.get("hunt_count", 0)),)).fetchone()["rk"]
            ch_r = conn.execute("SELECT COUNT(*) + 1 AS rk FROM game_stats WHERE chop_count > ?", (int(st.get("chop_count", 0)),)).fetchone()["rk"]
    return (
        f"📍 **Thứ hạng của {display_name or uid}:**\n"
        f"• Phú hộ (Ngân phiếu): **#{xu_r}** ({int(w['balance']):,} Ngân phiếu)\n"
        f"• Streak điểm danh: **#{st_r}** ({int(w['streak'])} ngày)\n"
        f"• Cần thủ (Câu cá): **#{fi_r}** ({int(st.get('fish_count', 0))} lượt)\n"
        f"• Thợ săn (Săn thú): **#{hu_r}** ({int(st.get('hunt_count', 0))} lượt)\n"
        f"• Tiều phu (Chặt cây): **#{ch_r}** ({int(st.get('chop_count', 0))} lượt)"
    )


def get_profile_card_text(discord_id: str, display_name: str = "") -> str:
    uid = str(discord_id)
    w = get_or_create_wallet(uid, display_name)
    st = get_game_stats(uid, display_name)
    act = get_user_activity(uid)
    tier = _resolve_tier_for_level(int(act["level"]))
    inv = get_inventory(uid)
    pets = get_shop_items_config().get("pets") or []
    owned_pets = [f"{p['emoji']} {p['name']}" for p in pets if inv.get(str(p["id"]), 0) > 0]
    pet_str = ", ".join(owned_pets) if owned_pets else "Chưa có (xem `spet`)"
    with _DB_LOCK:
        with _connect() as conn:
            b_row = conn.execute("SELECT deposit_balance, loan_balance FROM bank_accounts WHERE discord_id = ?", (uid,)).fetchone()
    dep = int(b_row["deposit_balance"]) if b_row else 0
    loan = int(b_row["loan_balance"]) if b_row else 0
    bio = (st.get("bio") or "").strip()
    bio_line = f"\n• Giới thiệu: *{bio}*" if bio else "\n• Giới thiệu: *(Chưa đặt — dùng `sbio <nội_dung>`)*"
    from economy.economy_plus import get_multi_wallet, TITLES_CATALOG, TICKET_ICON, KCT_ICON, ORBS_ICON, RUBY_ICON
    mw = get_multi_wallet(uid, display_name)
    t_label = TITLES_CATALOG.get(mw["title"], {}).get("name", mw["title"]) if mw["title"] else "Không có."
    p_label = mw["province"] if mw["province"] else "Chưa đặt"
    return (
        f"🪪 **THẺ HỒ SƠ — {display_name or uid}**\n"
        f"• {tier['emoji']} Cấp độ: **Lv.{act['level']}** ({tier['title']}) | Danh hiệu: **{t_label}** | 📍 {p_label}\n"
        f"• Ví Ngân phiếu: **{int(w['balance']):,} Ngân phiếu {COIN_ICON}** | Ngân hàng: **{dep:,} Ngân phiếu** | Nợ: **{loan:,} Ngân phiếu**\n"
        f"• Đa tiền tệ: **{mw['xu']:,} {TICKET_ICON} Xu** | **{mw['vanngocnap']:,} {KCT_ICON} Văn ngọc nạp** | **{mw['vanngockhoa']:,} {ORBS_ICON} Văn ngọc khóa** | **{mw['vanngocmay']:,} {RUBY_ICON} Văn ngọc mây** | Streak: **{int(w['streak'])} ngày**\n"
        f"• Thú cưng: **{pet_str}**\n"
        f"• Hoạt động: 🎣 **{int(st.get('fish_count', 0))}** | ⛏️ **{int(st.get('mine_count', 0))}** | 🏹 **{int(st.get('hunt_count', 0))}** | 🪓 **{int(st.get('chop_count', 0))}** | 🔥 **{int(st.get('smelt_count', 0))}**\n"
        f"• Tài Xỉu: Thắng **{int(st.get('taixiu_wins', 0))}** / Thua **{int(st.get('taixiu_losses', 0))}** "
        f"(+{int(st.get('total_won', 0)):,} / -{int(st.get('total_lost', 0)):,} Ngân phiếu)"
        f"{bio_line}"
    )


