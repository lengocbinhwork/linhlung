"""community_features.py — UI tương tác, định tuyến lệnh kinh tế & re-export tương thích ngược."""
from shared.logger_setup import get_logger
from shared.win_announce import announce_big_win
_log = get_logger("community_features")

import asyncio
import json
import os
import random
import string
import time
from datetime import datetime, timedelta, timezone
from typing import Any

_BG_TAIXIU_TASKS: set[asyncio.Task[Any]] = set()

try:
    import discord
except ImportError:
    discord = None

from shared.app_state import get_state
from shared.config import (
    HALL_OF_FAME_CHANNEL_ID,
    SECT_CHANNEL_ID,
    get_activity_roles_config,
    get_sects_roles_config,
    get_shop_items_config,
)
from services.db_core import _DB_LOCK, _connect
from services.utils import format_member_roles_str, get_member_roles

# Re-export toàn bộ lõi từ community_core, community_bank & community_games (tương thích ngược 100%)
from community.community_core import (  # noqa: F401
    _BANK_DEPOSIT_RATE,
    _BANK_LOAN_RATE,
    _BANK_MAX_LOAN,
    _BUYABLE_SECTIONS,
    _CHOP_COOLDOWN_SEC,
    _FIRST_LOGIN_EVENT_ID,
    _FIRST_LOGIN_EVENT_REWARD,
    _FISH_COOLDOWN_SEC,
    _HUNT_COOLDOWN_SEC,
    _MINE_COOLDOWN_SEC,
    _SEC_PER_DAY,
    _SELLABLE_SECTIONS,
    _TAIXIU_BET_DURATION_SEC,
    _TAIXIU_COOLDOWN_SEC,
    _TAIXIU_COOLDOWN_UNTIL,
    _TAIXIU_MAX_BET,
    _TAIXIU_ROUNDS,
    _VN_TZ,
    _find_shop_item,
    _format_wait_time,
    _get_tool_bonus,
    _is_collectible,
    _now_iso,
    _rarity_badge,
    _roll_loot,
    _today_vn,
    _xp_for_next_level,
    admin_adjust_coins,
    asyncio,
    atomic_spend_coins,
    build_collection_embed,
    buy_item,
    claim_daily,
    claim_first_login_event,
    discord,
    do_fishing,
    do_mining,
    sell_item,
    transfer_coins,
)
from economy.community_bank import (  # noqa: F401
    _sync_bank_interest_locked,
    bank_borrow,
    bank_deposit,
    bank_repay,
    bank_withdraw,
    get_economy_leaderboard,
    open_bank_account,
)
from community.community_games import (  # noqa: F401
    _bump_game_stat,
    _ensure_game_stats_locked,
    _gen_round_id,
    _get_cooldown_remaining_db,
    _has_weapon,
    _mark_daily_quest,
    _normalize_taixiu_pick,
    _parse_bet_token,
    _pick_label,
    _render_quick_bet_panel,
    _set_cooldown_db,
    _try_acquire_cooldown_db,
    Any,
    COIN_ICON,
    DB_ERRORS,
    TAIXIU_SUM_MULTIPLIERS,
    add_coins,
    add_inventory_item,
    calc_taixiu_payout,
    claim_daily_quest_reward,
    do_hunting,
    do_logging,
    do_smelting,
    gen_short_id,
    get_bank_status,
    get_cooldowns_status,
    get_daily_quests,
    get_game_prefs,
    get_game_stats,
    get_inventory,
    get_leaderboard_by_type,
    get_logger,
    get_member_collections,
    get_or_create_wallet,
    get_profile_card_text,
    get_round_info,
    get_tx_history,
    get_user_activity,
    get_user_rank_place,
    record_collection_item,
    record_tx,
    save_game_prefs,
    save_game_round,
    sell_category,
    set_user_bio,
)

# ==============================================================================
# 2. NÚT TẶNG XU NHANH CHO LỆNH ĂN XIN (sanxin)
# ==============================================================================
if discord is not None:
    class BegDonateButton(discord.ui.Button):
        def __init__(self, target_id: int, target_name: str, amount: int):
            super().__init__(
                label=f"Tặng {amount} Ngân phiếu",
                emoji=COIN_ICON,
                style=discord.ButtonStyle.success if amount >= 50 else discord.ButtonStyle.secondary,
            )
            self.target_id = int(target_id)
            self.target_name = target_name
            self.amount = int(amount)

        async def callback(self, interaction: discord.Interaction):
            donor = interaction.user
            d_name = getattr(donor, "display_name", None) or donor.name
            ok, msg = await asyncio.to_thread(
                transfer_coins,
                str(donor.id),
                d_name,
                str(self.target_id),
                self.target_name,
                self.amount,
            )
            if ok:
                await interaction.response.send_message(msg)
            else:
                await interaction.response.send_message(f"⚠️ {msg}", ephemeral=True)


    class BegDonateView(discord.ui.View):
        def __init__(self, target_id: int, target_name: str):
            super().__init__(timeout=300)
            for amt in (10, 50, 100):
                self.add_item(BegDonateButton(target_id, target_name, amt))


# ==============================================================================
# 3. XỬ LÝ TOÀN BỘ LỆNH KINH TẾ ẢO & TRÒ CHƠI (TIỀN TỐ "s" HOẶC "S")
# ==============================================================================
def _build_taixiu_panel_text(round_state: dict[str, Any] | None, now_m: float | None = None) -> str:
    if not round_state or not round_state.get("active"):
        return (
            "🎲 **SÒNG TÀI XỈU — GIẢI TRÍ ĐƯỜNG**\n"
            "• Chọn cửa đặt bên dưới (**Tài/Xỉu/Chẵn/Lẻ: x2** | **Tổng 3–18: x6 đến x150**)\n"
            "• Đếm ngược **30 giây** • Giãn cách **15 giây** • Cược tối đa **500.000 Ngân phiếu**\n"
            "• Bấm **⚡ Đặt Cược Nhanh** để chọn/sửa 5 mức cược lối tắt trước khi bấm cửa!"
        )
    nm = time.monotonic() if now_m is None else now_m
    rem_s = max(1, int(round_state["end_ts"] - nm + 0.999))
    rid = round_state["round_id"]
    bets: dict[str, dict[str, Any]] = round_state.get("bets") or {}
    total_pot = sum(int(b["amount"]) for b in bets.values())
    lines = [
        f"🎲 **PHIÊN TÀI XỈU `{rid}`** — Còn **{rem_s} giây** (xổ <t:{round_state['end_unix']}:R>)",
        f"• Tổng quỹ cược: **{total_pot:,} Ngân phiếu {COIN_ICON}** ({len(bets)} người chơi)",
    ]
    for b in list(bets.values())[:8]:
        lines.append(f"  - **{b['name']}**: {_pick_label(b['pick'])} (**{int(b['amount']):,} Ngân phiếu**)")
    if len(bets) > 8:
        lines.append(f"  - ...và {len(bets) - 8} người chơi khác")
    lines.append("• *Cược thêm bằng nút bên dưới hoặc `staixiu <tai|xiu|chan|le|3..18> <số>`.*")
    return "\n".join(lines)


_TAIXIU_LOCKS: dict[tuple[int, int], asyncio.Lock] = {}


def _get_taixiu_channel_lock(cid: int) -> asyncio.Lock:
    loop_id = id(asyncio.get_running_loop())
    stale_keys = [k for k in list(_TAIXIU_LOCKS.keys()) if k[0] != loop_id and not _TAIXIU_LOCKS[k].locked()]
    for sk in stale_keys:
        _TAIXIU_LOCKS.pop(sk, None)
    key = (loop_id, int(cid))
    lk = _TAIXIU_LOCKS.get(key)
    if lk is None:
        lk = asyncio.Lock()
        _TAIXIU_LOCKS[key] = lk
    return lk


async def _place_taixiu_bet(
    channel,
    uid: str,
    uname: str,
    pick: str,
    bet: int,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Đặt cược Tài Xỉu nguyên tử và mở phiên mới nếu chưa có (chống race condition)."""
    if bet <= 0 or bet > _TAIXIU_MAX_BET:
        return False, f"⚠️ Mức cược phải từ **1** đến **{_TAIXIU_MAX_BET:,} Ngân phiếu {COIN_ICON}**.", None
    cid = int(getattr(channel, "id", 0))
    async with _get_taixiu_channel_lock(cid):
        now_m = time.monotonic()
        active_round = _TAIXIU_ROUNDS.get(cid)
        if not active_round or not active_round.get("active"):
            cd_until = _TAIXIU_COOLDOWN_UNTIL.get(cid)
            if cd_until is not None and now_m < cd_until:
                wait_txt = _format_wait_time(cd_until - now_m)
                return False, f"⏳ Vừa kết thúc phiên Tài Xỉu! Vui lòng chờ **{wait_txt}** nữa mới mở phiên mới nhé.", None
        elif uid in active_round["bets"]:
            prev = active_round["bets"][uid]
            rem_s = max(1, int(active_round["end_ts"] - now_m + 0.999))
            return False, (
                f"⚠️ **{uname}**, bạn đã đặt **{_pick_label(prev['pick'])} {int(prev['amount']):,} Ngân phiếu {COIN_ICON}** "
                f"ở phiên `{active_round['round_id']}` rồi! Chờ xổ sau **{rem_s} giây** nhé."
            ), active_round

        ok_spend, cur_bal = await asyncio.to_thread(atomic_spend_coins, uid, bet, uname)
        if not ok_spend:
            return False, f"⚠️ Không đủ Ngân phiếu để cược **{bet:,} Ngân phiếu {COIN_ICON}** (số dư: **{cur_bal:,} Ngân phiếu {COIN_ICON}**).", active_round

        await asyncio.to_thread(record_tx, uid, "bet", -bet, cur_bal, f"Cược Tài Xỉu {_pick_label(pick)}")
        await asyncio.to_thread(_mark_daily_quest, uid, "bet_done")

        # Kiểm tra lại trạng thái mới nhất sau khi await để tránh ghi đè phiên đã đóng/phiên mới
        now_m = time.monotonic()
        active_round = _TAIXIU_ROUNDS.get(cid)
        if not active_round or not active_round.get("active"):
            _st = get_state()
            _st.taixiu_round_seq += 1
            rno = _st.taixiu_round_seq
            rid = _gen_round_id()
            end_ts = now_m + _TAIXIU_BET_DURATION_SEC
            end_unix = int(time.time() + _TAIXIU_BET_DURATION_SEC)
            round_state: dict[str, Any] = {
                "active": True,
                "round_no": rno,
                "round_id": rid,
                "end_ts": end_ts,
                "end_unix": end_unix,
                "bets": {uid: {"name": uname, "pick": pick, "amount": bet}},
            }
            from services.db_core import record_pending_bet
            await asyncio.to_thread(record_pending_bet, rid, "taixiu", uid, bet, uname)
            _TAIXIU_ROUNDS[cid] = round_state
            _tx_task = asyncio.create_task(_run_taixiu_round(channel, cid, rno))
            _BG_TAIXIU_TASKS.add(_tx_task)
            _tx_task.add_done_callback(_BG_TAIXIU_TASKS.discard)
            round_state["task"] = _tx_task
            return True, (
                f"🎲 **MỞ PHIÊN TÀI XỈU `{rid}`** — Đếm ngược đặt cược **30 giây** (xổ <t:{end_unix}:R>)!\n"
                f"• Mở sòng: **{uname}** đặt **{_pick_label(pick)}** (**{bet:,} Ngân phiếu {COIN_ICON}**)"
            ), round_state

        from services.db_core import record_pending_bet
        await asyncio.to_thread(record_pending_bet, active_round["round_id"], "taixiu", uid, bet, uname)
        active_round["bets"][uid] = {"name": uname, "pick": pick, "amount": bet}
        rem_s = max(1, int(active_round["end_ts"] - now_m + 0.999))
        return True, (
            f"✅ **{uname}** đã đặt **{_pick_label(pick)}** (**{bet:,} Ngân phiếu {COIN_ICON}**) "
            f"vào phiên `{active_round['round_id']}`! Xổ sau **{rem_s} giây** (<t:{active_round['end_unix']}:R>)."
        ), active_round


def _make_taixiu_view(channel):
    if discord is None:
        return None
    from community.game_ui import QuickBetConfigView, TaiXiuPanelView

    async def _on_bet(interaction: discord.Interaction, pick: str):
        u = interaction.user
        u_id = str(u.id)
        u_name = getattr(u, "display_name", None) or u.name
        prefs = await asyncio.to_thread(get_game_prefs, u_id)
        if not prefs.get("all_games_enabled", True) or not prefs.get("taixiu_enabled", True):
            await interaction.response.send_message(
                "🔕 Bạn đang tắt **Tài Xỉu** trong cài đặt Đặt Cược Nhanh. Bấm `⚡ Đặt Cược Nhanh` để bật lại!",
                ephemeral=True,
            )
            return
        amt = int(prefs.get("quick_bet_amount", 50))
        # Dùng đúng channel được truyền vào factory: hub Giải trí đường mở sòng trong
        # "phòng ảo" (EphemeralChannel) theo (kênh, người dùng). Trước đây lấy
        # interaction.channel nên phiên bị key theo kênh thật, panel luôn hiện "chưa có
        # phiên" và kết quả bị phát công khai.
        ok, msg, rs = await _place_taixiu_bet(channel, u_id, u_name, pick, amt)
        await interaction.response.send_message(msg, ephemeral=True)

    async def _on_quick_cfg(interaction: discord.Interaction):
        u_id = str(interaction.user.id)
        prefs = await asyncio.to_thread(get_game_prefs, u_id)
        view = QuickBetConfigView(u_id, prefs, save_game_prefs, _render_quick_bet_panel)
        await interaction.response.send_message(
            _render_quick_bet_panel(prefs),
            view=view,
            ephemeral=True,
        )

    return TaiXiuPanelView(_on_bet, _on_quick_cfg, timeout=60.0)


async def handle_economy_command(message, content: str, low_cmd: str) -> bool:
    """Điều phối các lệnh tiền tố s/S qua dispatch map trong community/economy_cmd_service.py."""
    import sys
    from community.economy_cmd_service import dispatch_economy_command

    clean = (content or "").strip()
    if not clean or clean[0] not in ("s", "S"):
        return False
    parts = clean.split()
    cmd = parts[0].lower()
    args = parts[1:]
    uid = str(message.author.id)
    uname = getattr(message.author, "display_name", None) or message.author.name

    cf_mod = sys.modules[__name__]
    if await dispatch_economy_command(cf_mod, message, cmd, args, uid, uname, content, low_cmd):
        return True
    from economy.economy_router import handle_economy_plus_command
    if await handle_economy_plus_command(message, content, cmd, args):
        return True
    return False


async def _run_taixiu_round(channel, cid: int, round_no: int) -> None:
    """Đếm ngược 30 giây đặt cược Tài Xỉu, công bố kết quả, lưu lịch sử phiên & bật giãn cách 15 giây."""
    try:
        warn_delay = max(0.0, _TAIXIU_BET_DURATION_SEC - 10.0)
        if warn_delay > 0:
            await asyncio.sleep(warn_delay)
            rs_mid = _TAIXIU_ROUNDS.get(cid)
            if rs_mid and rs_mid.get("active") and rs_mid.get("round_no") == round_no:
                await channel.send(f"⏰ Phiên Tài Xỉu `{rs_mid['round_id']}` còn **10 giây** để đặt cược!")
        await asyncio.sleep(_TAIXIU_BET_DURATION_SEC - warn_delay)

        rs = _TAIXIU_ROUNDS.pop(cid, None)
        if not rs or rs.get("round_no") != round_no:
            return
        rs["active"] = False
        _TAIXIU_COOLDOWN_UNTIL[cid] = time.monotonic() + _TAIXIU_COOLDOWN_SEC

        rid = rs.get("round_id") or _gen_round_id()
        d = [random.randint(1, 6) for _ in range(3)]
        total = sum(d)
        tx_lbl = "Tài" if total >= 11 else "Xỉu"
        cl_lbl = "Chẵn" if total % 2 == 0 else "Lẻ"
        summary = f"{tx_lbl} • {cl_lbl}"

        bets: dict[str, dict[str, Any]] = rs.get("bets") or {}
        from services.db_core import clear_pending_round
        await asyncio.to_thread(save_game_round, rid, cid, d, total, summary, bets)
        await asyncio.to_thread(clear_pending_round, rid)

        lines = [
            f"🎲 **KẾT QUẢ TÀI XỈU `{rid}`**: `{d[0]}-{d[1]}-{d[2]}` = **{total} ({summary})**"
        ]
        for p_uid, info in bets.items():
            p_name = info["name"]
            p_bet = int(info["amount"])
            p_pick = info["pick"]
            payout = calc_taixiu_payout(p_pick, p_bet, total)
            if payout > 0:
                profit = payout - p_bet
                bal = await asyncio.to_thread(add_coins, p_uid, payout, p_name)
                await asyncio.to_thread(_bump_game_stat, p_uid, p_name, taixiu_wins=1, total_won=profit)
                await asyncio.to_thread(record_tx, p_uid, "win", payout, bal, f"Thắng Tài Xỉu {rid} ({_pick_label(p_pick)})")
                lines.append(f"• 🏆 **{p_name}** ({_pick_label(p_pick)}) thắng **+{profit:,} Ngân phiếu {COIN_ICON}** → **{bal:,} Ngân phiếu {COIN_ICON}**")
            else:
                w_after = await asyncio.to_thread(get_or_create_wallet, p_uid, p_name)
                await asyncio.to_thread(_bump_game_stat, p_uid, p_name, taixiu_losses=1, total_lost=p_bet)
                lines.append(f"• ❌ **{p_name}** ({_pick_label(p_pick)}) thua **-{p_bet:,} Ngân phiếu {COIN_ICON}** → **{int(w_after['balance']):,} Ngân phiếu {COIN_ICON}**")
        lines.append(f"⏳ *Giãn cách **15 giây** trước khi mở phiên mới • Tra cứu lại: `sid {rid}`.*")
        await channel.send("\n".join(lines))
        # Thắng lớn: ngoại lệ công khai (tự xoá sau 15 phút) — kể cả khi bảng là ephemeral.
        ann_channel = getattr(channel, "public_channel", None) or channel
        await announce_big_win(ann_channel, lines, game_label="Tài Xỉu", round_id=rid)
    except asyncio.CancelledError:
        # Tắt bot/huỷ task giữa phiên: phải nhả phiên + bật giãn cách, nếu không kênh bị treo
        # ở trạng thái "đang có phiên" cho tới lần restart sau.
        _TAIXIU_ROUNDS.pop(cid, None)
        _TAIXIU_COOLDOWN_UNTIL[cid] = time.monotonic() + _TAIXIU_COOLDOWN_SEC
        raise
    except Exception as tx_round_err:
        _log.info("%s", f'[TAIXIU] Lỗi phiên round={round_no} channel={cid}: {tx_round_err}')
        _TAIXIU_ROUNDS.pop(cid, None)
        _TAIXIU_COOLDOWN_UNTIL[cid] = time.monotonic() + _TAIXIU_COOLDOWN_SEC

# Re-export từ community_activity.py (tương thích ngược)
from community.community_activity import (  # noqa: E402,F401
    _resolve_tier_for_level,
    get_activity_leaderboard,
    process_hall_of_fame_activity,
    record_chat_activity,
    SectButtonPanelView,
    send_sect_button_panel,
)
