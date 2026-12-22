"""community_features.py — UI tương tác, định tuyến lệnh kinh tế & re-export tương thích ngược."""
from core.logger_setup import get_logger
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
    discord = None

from core.config import (
    HALL_OF_FAME_CHANNEL_ID,
    SECT_CHANNEL_ID,
    get_activity_roles_config,
    get_sects_roles_config,
    get_shop_items_config,
)
from services.db_core import _DB_LOCK, _connect
from core.memory_engine import upsert_member_profile
from services.utils import format_member_roles_str, get_member_roles

# Re-export toàn bộ lõi từ community_core, community_bank & community_games (tương thích ngược 100%)
from community.community_core import *  # noqa: F401,F403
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
    _TAIXIU_ROUND_SEQ,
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
)
from economy.community_bank import (  # noqa: F401
    _sync_bank_interest_locked,
    bank_borrow,
    bank_deposit,
    bank_repay,
    bank_withdraw,
    get_bank_status,
    get_economy_leaderboard,
    open_bank_account,
)
from community.community_games import *  # noqa: F401,F403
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
)

# ==============================================================================
# 2. NÚT TẶNG XU NHANH CHO LỆNH ĂN XIN (sanxin)
# ==============================================================================
if discord is not None:
    class BegDonateButton(discord.ui.Button):
        def __init__(self, target_id: int, target_name: str, amount: int):
            super().__init__(
                label=f"Tặng {amount} xu",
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
            "• Đếm ngược **30 giây** • Giãn cách **15 giây** • Cược tối đa **500.000 xu**\n"
            "• Bấm **⚡ Đặt Cược Nhanh** để chọn/sửa 5 mức cược lối tắt trước khi bấm cửa!"
        )
    nm = time.monotonic() if now_m is None else now_m
    rem_s = max(1, int(round_state["end_ts"] - nm + 0.999))
    rid = round_state["round_id"]
    bets: dict[str, dict[str, Any]] = round_state.get("bets") or {}
    total_pot = sum(int(b["amount"]) for b in bets.values())
    lines = [
        f"🎲 **PHIÊN TÀI XỈU `{rid}`** — Còn **{rem_s} giây** (xổ <t:{round_state['end_unix']}:R>)",
        f"• Tổng quỹ cược: **{total_pot:,} xu {COIN_ICON}** ({len(bets)} người chơi)",
    ]
    for b in list(bets.values())[:8]:
        lines.append(f"  - **{b['name']}**: {_pick_label(b['pick'])} (**{int(b['amount']):,} xu**)")
    if len(bets) > 8:
        lines.append(f"  - ...và {len(bets) - 8} người chơi khác")
    lines.append("• *Cược thêm bằng nút bên dưới hoặc `staixiu <tai|xiu|chan|le|3..18> <xu>`.*")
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
        return False, f"⚠️ Mức cược phải từ **1** đến **{_TAIXIU_MAX_BET:,} xu {COIN_ICON}**.", None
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
                f"⚠️ **{uname}**, bạn đã đặt **{_pick_label(prev['pick'])} {int(prev['amount']):,} xu {COIN_ICON}** "
                f"ở phiên `{active_round['round_id']}` rồi! Chờ xổ sau **{rem_s} giây** nhé."
            ), active_round

        ok_spend, cur_bal = await asyncio.to_thread(atomic_spend_coins, uid, bet, uname)
        if not ok_spend:
            return False, f"⚠️ Không đủ xu để cược **{bet:,} xu {COIN_ICON}** (số dư: **{cur_bal:,} xu {COIN_ICON}**).", active_round

        await asyncio.to_thread(record_tx, uid, "bet", -bet, cur_bal, f"Cược Tài Xỉu {_pick_label(pick)}")
        await asyncio.to_thread(_mark_daily_quest, uid, "bet_done")

        # Kiểm tra lại trạng thái mới nhất sau khi await để tránh ghi đè phiên đã đóng/phiên mới
        now_m = time.monotonic()
        active_round = _TAIXIU_ROUNDS.get(cid)
        if not active_round or not active_round.get("active"):
            global _TAIXIU_ROUND_SEQ
            _TAIXIU_ROUND_SEQ += 1
            rno = _TAIXIU_ROUND_SEQ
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
            round_state["task"] = asyncio.create_task(_run_taixiu_round(channel, cid, rno))
            return True, (
                f"🎲 **MỞ PHIÊN TÀI XỈU `{rid}`** — Đếm ngược đặt cược **30 giây** (xổ <t:{end_unix}:R>)!\n"
                f"• Mở sòng: **{uname}** đặt **{_pick_label(pick)}** (**{bet:,} xu {COIN_ICON}**)"
            ), round_state

        from services.db_core import record_pending_bet
        await asyncio.to_thread(record_pending_bet, active_round["round_id"], "taixiu", uid, bet, uname)
        active_round["bets"][uid] = {"name": uname, "pick": pick, "amount": bet}
        rem_s = max(1, int(active_round["end_ts"] - now_m + 0.999))
        return True, (
            f"✅ **{uname}** đã đặt **{_pick_label(pick)}** (**{bet:,} xu {COIN_ICON}**) "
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
        ok, msg, rs = await _place_taixiu_bet(interaction.channel or channel, u_id, u_name, pick, amt)
        await interaction.response.send_message(msg, ephemeral=not ok)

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
    """Xử lý lệnh kinh tế ảo & mini-game dùng tiền tố s / S (không dùng dấu gạch dưới _)."""
    clean = (content or "").strip()
    if not clean or clean[0] not in ("s", "S"):
        return False
    parts = clean.split()
    cmd = parts[0].lower()
    args = parts[1:]

    uid = str(message.author.id)
    uname = getattr(message.author, "display_name", None) or message.author.name

    # Menu hướng dẫn 6 danh mục (dropdown tương tác)
    if cmd in ("strogiup", "strogiúp", "shelp", "smenu", "skinhte", "sgame", "s"):
        if discord is not None:
            from community.game_ui import HelpMenuView, build_help_embed
            embed = build_help_embed(None)
            await message.channel.send(embed=embed, view=HelpMenuView())
        else:
            await message.channel.send(
                f"{COIN_ICON} **LỆNH KINH TẾ & TRÒ CHƠI (tiền tố `s` / `S`):**\n"
                "• Kinh tế: `sdiemdanh` • `svi` • `sanxin` • `stangxu` • `sls` • `snv` • `sbank`\n"
                "• Trò chơi: `staixiu` • `stungxu` • `sid <mã>`\n"
                "• Tài nguyên: `scauca` • `sdaomo` • `sluyenkim` • `ssanthu` • `schatcay` • `scd`\n"
                "• Kho đồ: `scuahang` • `smua` • `stui` • `sban` • `sbosuutam` • `spet` • `svukhi` • `sriu`\n"
                "• Xếp hạng: `sbxh` • `sbxhfish` • `sbxhstreak` • `sbxhsanthu` • `sbxhcc` • `splace` • `spc` • `scap`"
            )
        return True

    if cmd in ("stanthu", "sstart", "sgs"):
        ev_ok, ev_amt, ev_bal = await asyncio.to_thread(claim_first_login_event, uid, uname)
        if ev_ok:
            await message.channel.send(
                f"🎉 **EVENT ĐĂNG NHẬP LẦN ĐẦU — QUÀ TÂN THỦ!**\n"
                f"Chào mừng **{uname}**! Bạn nhận ngay **+{ev_amt:,} xu {COIN_ICON}** → Tổng số dư: **{ev_bal:,} xu {COIN_ICON}**!\n"
                f"*(Mỗi tài khoản chỉ nhận 1 lần duy nhất • Gõ `shelp` để xem toàn bộ lệnh trò chơi)*"
            )
        else:
            await message.channel.send(
                f"✅ **{uname}** đã nhận quà Event đăng nhập lần đầu (**10.000 xu**) rồi! Số dư hiện tại: **{ev_bal:,} xu {COIN_ICON}**."
            )
        return True

    if cmd in ("sdiemdanh", "sdaily"):
        ev_ok, ev_amt, ev_bal_after_ev = await asyncio.to_thread(claim_first_login_event, uid, uname)
        ok, reward, new_bal, streak = await asyncio.to_thread(claim_daily, uid, uname)
        ev_banner = (
            f"\n🎊 **BONUS EVENT ĐĂNG NHẬP LẦN ĐẦU:** Nhận thêm **+{ev_amt:,} xu {COIN_ICON}**!"
            if ev_ok else ""
        )
        if not ok:
            if ev_ok:
                await message.channel.send(
                    f"🎉 **{uname}** đã nhận **+{ev_amt:,} xu {COIN_ICON}** từ **Event Đăng Nhập Lần Đầu**! "
                    f"Số dư mới: **{ev_bal_after_ev:,} xu {COIN_ICON}** (hôm nay bạn đã điểm danh rồi)."
                )
            else:
                await message.channel.send(f"⏰ **{uname}** hôm nay đã điểm danh rồi! Số dư hiện tại: **{new_bal:,} xu {COIN_ICON}**.")
        else:
            from economy.economy_plus import award_daily_bonus_currencies
            bonus_parts = await asyncio.to_thread(award_daily_bonus_currencies, uid, uname, streak)
            bonus_note = (" + " + ", ".join(f"**{x}**" for x in bonus_parts)) if bonus_parts else ""
            await asyncio.to_thread(record_tx, uid, "daily", reward, new_bal, f"Điểm danh ngày (streak {streak})")
            await message.channel.send(
                f"🎁 **{uname}** điểm danh thành công! Nhận **+{reward:,} xu {COIN_ICON}**{bonus_note} "
                f"(chuỗi **{streak} ngày**) → Tổng: **{new_bal:,} xu {COIN_ICON}**."
                f"{ev_banner}"
            )
        return True

    if cmd in ("svi", "sxu", "sbalance", "sbal"):
        w = await asyncio.to_thread(get_or_create_wallet, uid, uname)
        act = await asyncio.to_thread(get_user_activity, uid)
        tier = _resolve_tier_for_level(int(act["level"]))
        await message.channel.send(
            f"💰 Ví của **{uname}**: **{int(w['balance']):,} xu {COIN_ICON}** | Chuỗi điểm danh: **{int(w['streak'])} ngày**\n"
            f"{tier['emoji']} Cấp độ: **Lv.{act['level']}** ({tier['title']})"
        )
        return True

    if cmd == "sstreak":
        w = await asyncio.to_thread(get_or_create_wallet, uid, uname)
        await message.channel.send(f"🔥 Chuỗi điểm danh hiện tại của **{uname}**: **{int(w['streak'])} ngày** liên tiếp.")
        return True

    if cmd == "sticket":
        st = await asyncio.to_thread(get_game_stats, uid, uname)
        await message.channel.send(f"🎫 **{uname}** đang có **{int(st.get('tickets', 0))} Vé** sự kiện.")
        return True

    if cmd in ("sls", "slichsu"):
        rows = await asyncio.to_thread(get_tx_history, uid, 10)
        if not rows:
            await message.channel.send(f"📜 **{uname}** chưa có giao dịch nào được ghi nhận.")
            return True
        lines = [f"📜 **10 giao dịch gần nhất của {uname}:**"]
        for r in rows:
            amt = int(r["amount"])
            sign = f"+{amt:,}" if amt >= 0 else f"{amt:,}"
            lines.append(f"• `{r['created_at']}` | **{sign} xu** ({r['tx_type']}) — {r['note']}")
        await message.channel.send("\n".join(lines)[:1900])
        return True

    if cmd in ("snv", "squest"):
        if args and args[0].lower() in ("nhan", "nhận", "claim"):
            _, reply = await asyncio.to_thread(claim_daily_quest_reward, uid, uname)
            await message.channel.send(reply)
            return True
        q = await asyncio.to_thread(get_daily_quests, uid)
        def _mark(v):
            return "✅" if int(v or 0) > 0 else "⬜"
        status = "✅ Đã nhận thưởng" if q.get("claimed") else (
            "🎁 Sẵn sàng nhận! Gõ `snv nhan`" if int(q["done_count"]) >= 3 else f"Tiến độ: **{q['done_count']}/3**"
        )
        await message.channel.send(
            f"📋 **Nhiệm Vụ Ngày của {uname}** ({status})\n"
            f"• {_mark(q.get('fish_done'))} Câu cá (`scauca`) • {_mark(q.get('mine_done'))} Đào mỏ (`sdaomo`)\n"
            f"• {_mark(q.get('hunt_done'))} Săn thú (`ssanthu`) • {_mark(q.get('chop_done'))} Chặt cây (`schatcay`)\n"
            f"• {_mark(q.get('bet_done'))} Cược Tài Xỉu (`staixiu`)\n"
            f"• *Thưởng hoàn thành 3/5 hoạt động:* **+150 xu {COIN_ICON}** & **+1 Vé 🎫**."
        )
        return True

    if cmd == "sanxin":
        beg_lines = [
            f"🥣 <@{message.author.id}> đang chìa bát xin xu ngoài cổng Tiên Phủ!",
            f"Ai hảo tâm bấm nút tặng nhanh bên dưới hoặc gõ **`stangxu <@{message.author.id}> <số_xu>`** để tiếp sức nhé!",
        ]
        if discord is not None:
            await message.channel.send("\n".join(beg_lines), view=BegDonateView(message.author.id, uname))
        else:
            await message.channel.send("\n".join(beg_lines))
        return True

    async def _run_gathering_cmd(worker_fn, loading_text: str) -> None:
        ok, reply = await asyncio.to_thread(worker_fn, uid, uname)
        if not ok:
            await message.channel.send(reply)
            return
        loading_msg = await message.channel.send(loading_text)
        await asyncio.sleep(1.2)
        if loading_msg is not None and hasattr(loading_msg, "edit"):
            try:
                await loading_msg.edit(content=reply)
                return
            except Exception as edit_exc:
                _log.warning("[GATHER] Không thể chỉnh sửa tin nhắn chờ: %s", edit_exc)
        await message.channel.send(reply)

    if cmd in ("scauca", "sfishing", "sfish"):
        await _run_gathering_cmd(do_fishing, f"⏳ <@{uid}> đang thả câu hăng hái...")
        return True

    if cmd in ("sdaomo", "smine", "smining"):
        await _run_gathering_cmd(do_mining, f"⏳ <@{uid}> đang đào hăng hái...")
        return True

    if cmd == "ssanthu":
        await _run_gathering_cmd(do_hunting, f"⏳ <@{uid}> đang săn hăng hái...")
        return True

    if cmd == "schatcay":
        await _run_gathering_cmd(do_logging, f"⏳ <@{uid}> đang chặt hăng hái...")
        return True

    if cmd in ("sbosuutam", "sbst", "ssuutam", "strungbay"):
        mentions = getattr(message, "mentions", None) or []
        target = mentions[0] if mentions else message.author
        t_uid = str(target.id)
        t_name = getattr(target, "display_name", None) or target.name
        t_av = str(getattr(getattr(target, "display_avatar", None), "url", "") or "")
        cat_arg = next((a for a in args if not a.startswith("<@")), "")
        rendered = await asyncio.to_thread(build_collection_embed, t_uid, t_name, cat_arg, t_av)
        if discord is not None and isinstance(rendered, discord.Embed):
            await message.channel.send(embed=rendered)
        else:
            await message.channel.send(str(rendered))
        return True

    if cmd == "sluyenkim":
        target_arg = args[0] if args else ""
        _, reply = await asyncio.to_thread(do_smelting, uid, uname, target_arg)
        await message.channel.send(reply)
        return True

    if cmd == "scd":
        reply = await asyncio.to_thread(get_cooldowns_status, uid, uname)
        await message.channel.send(reply)
        return True

    if cmd == "stkcauca":
        st = await asyncio.to_thread(get_game_stats, uid, uname)
        await message.channel.send(f"🎣 Thống kê câu cá của **{uname}**: đã quăng cần **{int(st.get('fish_count', 0))} lượt**.")
        return True

    if cmd == "sbanca":
        _, reply = await asyncio.to_thread(sell_category, uid, uname, "fish")
        await message.channel.send(reply)
        return True

    if cmd == "sbanmo":
        _, reply = await asyncio.to_thread(sell_category, uid, uname, ["ores", "ingots"])
        await message.channel.send(reply)
        return True

    if cmd == "sbanthu":
        _, reply = await asyncio.to_thread(sell_category, uid, uname, "beasts")
        await message.channel.send(reply)
        return True

    if cmd == "sbango":
        _, reply = await asyncio.to_thread(sell_category, uid, uname, "woods")
        await message.channel.send(reply)
        return True

    if cmd in ("sore", "smo", "squang"):
        inv = await asyncio.to_thread(get_inventory, uid)
        cfg = get_shop_items_config()
        lines = [f"⛏️ **Kho quặng & thỏi của {uname}:**"]
        found = False
        for sec in ("ores", "ingots"):
            for x in cfg.get(sec) or []:
                q = inv.get(x["id"], 0)
                if q > 0:
                    found = True
                    lines.append(f"• {x['emoji']} **{x['name']}** (`{x['id']}`) × **{q}**")
        if not found:
            lines.append("• *(Trống — gõ `sdaomo` để đào quặng hoặc `sluyenkim` để luyện thỏi)*")
        await message.channel.send("\n".join(lines))
        return True

    if cmd == "sthu":
        inv = await asyncio.to_thread(get_inventory, uid)
        beasts = get_shop_items_config().get("beasts") or []
        owned = [f"• {x['emoji']} **{x['name']}** (`{x['id']}`) × **{inv[x['id']]}**" for x in beasts if inv.get(x["id"], 0) > 0]
        body = "\n".join(owned) if owned else "• *(Chưa có thú săn — gõ `ssanthu` để đi săn)*"
        await message.channel.send(f"🏹 **Kho thú săn của {uname}:**\n{body}")
        return True

    if cmd == "sgo":
        inv = await asyncio.to_thread(get_inventory, uid)
        woods = get_shop_items_config().get("woods") or []
        owned = [f"• {x['emoji']} **{x['name']}** (`{x['id']}`) × **{inv[x['id']]}**" for x in woods if inv.get(x["id"], 0) > 0]
        body = "\n".join(owned) if owned else "• *(Chưa có gỗ — gõ `schatcay` để đốn gỗ)*"
        await message.channel.send(f"🪓 **Kho gỗ của {uname}:**\n{body}")
        return True

    if cmd == "svukhi":
        cfg = get_shop_items_config()
        lines = ["⚔️ **VŨ KHÍ SĂN THÚ (`smua <mã>`):**"]
        for x in cfg.get("weapons") or []:
            lines.append(f"• {x['emoji']} **{x['name']}** (`{x['id']}`) — **{int(x['price']):,} xu {COIN_ICON}** — {x['desc']}")
        await message.channel.send("\n".join(lines))
        return True

    if cmd == "sriu":
        cfg = get_shop_items_config()
        lines = ["🪓 **RÌU CHẶT CÂY (`smua <mã>`):**"]
        for x in cfg.get("axes") or []:
            lines.append(f"• {x['emoji']} **{x['name']}** (`{x['id']}`) — **{int(x['price']):,} xu {COIN_ICON}** — {x['desc']}")
        await message.channel.send("\n".join(lines))
        return True

    if cmd == "spet":
        inv = await asyncio.to_thread(get_inventory, uid)
        pets = get_shop_items_config().get("pets") or []
        lines = [f"🐾 **Thú Cưng của {uname} (mua bằng `smua <mã>`):**"]
        for x in pets:
            mark = "✅ Đang nuôi" if inv.get(x["id"], 0) > 0 else f"**{int(x['price']):,} xu {COIN_ICON}**"
            lines.append(f"• {x['emoji']} **{x['name']}** (`{x['id']}`) — {mark} — {x['desc']}")
        await message.channel.send("\n".join(lines))
        return True

    if cmd == "sitem":
        cfg = get_shop_items_config()
        ing_str = " | ".join(f"{x['emoji']} `{x['id']}` ({x['recipe_qty']} `{x['recipe_from']}` → {x['sell_price']} xu)" for x in (cfg.get("ingots") or []))
        await message.channel.send(
            "📦 **VẬT PHẨM HIẾM & CÔNG THỨC LUYỆN KIM:**\n"
            f"• Thỏi kim loại (`sluyenkim`): {ing_str}\n"
            "• Vũ khí: `svukhi` • Rìu: `sriu` • Thú cưng: `spet` • Cửa hàng tổng: `scuahang`"
        )
        return True

    if cmd in ("scuahang", "sshop", "sshopban"):
        cfg = get_shop_items_config()
        lines = ["🏪 **CỬA HÀNG GIẢI TRÍ ĐƯỜNG (`smua <mã>`):**"]
        for t in cfg.get("tools") or []:
            lines.append(f"• {t['emoji']} **{t['name']}** (`{t['id']}`) — **{int(t['price']):,} xu {COIN_ICON}**")
        lines.append("• *Xem thêm:* `svukhi` (kiếm) • `sriu` (rìu) • `spet` (thú cưng) • `sluyenkim` (luyện thỏi)")
        lines.append("\n💎 **Bảng giá thu mua (`sban <mã|all>` — không thu mua rác 0 xu):**")
        fish_str = " | ".join(f"{x['emoji']}`{x['id']}`:{x['sell_price']}" for x in (cfg.get("fish") or []) if str(x.get("rarity", "")).lower() != "trash")
        ore_str = " | ".join(f"{x['emoji']}`{x['id']}`:{x['sell_price']}" for x in (cfg.get("ores") or []) if str(x.get("rarity", "")).lower() != "trash")
        beast_str = " | ".join(f"{x['emoji']}`{x['id']}`:{x['sell_price']}" for x in (cfg.get("beasts") or []) if str(x.get("rarity", "")).lower() != "trash")
        wood_str = " | ".join(f"{x['emoji']}`{x['id']}`:{x['sell_price']}" for x in (cfg.get("woods") or []) if str(x.get("rarity", "")).lower() != "trash")
        forest_items = [x for x in (cfg.get("forest_finds") or []) if str(x.get("rarity", "")).lower() != "trash"]
        lines.append(f"• Cá: {fish_str}")
        lines.append(f"• Quặng: {ore_str}")
        lines.append(f"• Thú: {beast_str}")
        lines.append(f"• Gỗ: {wood_str}")
        if forest_items:
            f_min = min(int(x["sell_price"]) for x in forest_items)
            f_max = max(int(x["sell_price"]) for x in forest_items)
            lines.append(f"• Rừng xanh ({len(forest_items)} loài chim/thú/ong/lan): **{f_min}–{f_max} xu** (`sbosuutam rung`)")
        await message.channel.send("\n".join(lines)[:1950])
        return True

    if cmd in ("smua", "sbuy"):
        if not args:
            await message.channel.send("⚠️ Cú pháp: `smua <mã_vật_phẩm> [số_lượng]` (xem mã bằng `scuahang`, `svukhi`, `sriu`, `spet`).")
            return True
        item_id = args[0]
        qty = int(args[1]) if (len(args) >= 2 and args[1].isdigit()) else 1
        _ok, reply = await asyncio.to_thread(buy_item, uid, uname, item_id, qty)
        await message.channel.send(reply)
        return True

    if cmd in ("sban", "ssell"):
        if not args:
            await message.channel.send("⚠️ Cú pháp: `sban <mã_vật_phẩm|all> [số_lượng]` (hoặc `sbanca`, `sbanmo`, `sbanthu`, `sbango`).")
            return True
        item_id = args[0]
        qty = int(args[1]) if (len(args) >= 2 and args[1].isdigit()) else None
        _ok, reply = await asyncio.to_thread(sell_item, uid, uname, item_id, qty)
        await message.channel.send(reply)
        return True

    if cmd in ("stui", "skho", "sinv"):
        inv = await asyncio.to_thread(get_inventory, uid)
        if not inv:
            await message.channel.send(f"🎒 Túi đồ của **{uname}** đang trống. Hãy thử `scauca`, `sdaomo`, `ssanthu`, `schatcay` hoặc `scuahang`!")
            return True
        lines = [f"🎒 **Túi đồ của {uname}:**"]
        for iid, q in sorted(inv.items()):
            _, meta = _find_shop_item(iid)
            if meta:
                lines.append(f"• {meta['emoji']} **{meta['name']}** (`{iid}`) × **{q}**")
            else:
                lines.append(f"• `{iid}` × **{q}**")
        await message.channel.send("\n".join(lines)[:1900])
        return True

    if cmd in ("stangxu", "sgive"):
        mentions = getattr(message, "mentions", None) or []
        amt_str = next((p for p in reversed(args) if _parse_bet_token(p) is not None), "")
        amt_val = _parse_bet_token(amt_str) if amt_str else None
        if not mentions or not amt_val:
            await message.channel.send("⚠️ Cú pháp: `stangxu @người_nhận <số_xu>`.")
            return True
        target = mentions[0]
        t_name = getattr(target, "display_name", None) or target.name
        ok, reply = await asyncio.to_thread(transfer_coins, uid, uname, str(target.id), t_name, amt_val)
        if ok:
            w1 = await asyncio.to_thread(get_or_create_wallet, uid, uname)
            w2 = await asyncio.to_thread(get_or_create_wallet, str(target.id), t_name)
            await asyncio.to_thread(record_tx, uid, "transfer_out", -amt_val, int(w1["balance"]), f"Tặng {t_name}")
            await asyncio.to_thread(record_tx, str(target.id), "transfer_in", amt_val, int(w2["balance"]), f"Nhận từ {uname}")
        await message.channel.send(reply)
        return True

    if cmd == "stungxu":
        bet_val = _parse_bet_token(args[1]) if len(args) >= 2 else None
        if len(args) < 2 or args[0].lower() not in ("ngua", "sap", "ngửa", "sấp") or not bet_val:
            await message.channel.send("⚠️ Cú pháp: `stungxu <ngua|sap> <số_xu>`.")
            return True
        pick = "ngua" if args[0].lower() in ("ngua", "ngửa") else "sap"
        ok_spend, bal = await asyncio.to_thread(atomic_spend_coins, uid, bet_val, uname)
        if not ok_spend:
            await message.channel.send(f"⚠️ Tiền cược không hợp lệ (số dư: **{bal:,} xu {COIN_ICON}**).")
            return True
        res = random.choice(["ngua", "sap"])
        label = "Ngửa" if res == "ngua" else "Sấp"
        if pick == res:
            bal = await asyncio.to_thread(add_coins, uid, bet_val * 2, uname)
            await asyncio.to_thread(record_tx, uid, "win", bet_val, bal, f"Thắng tung xu ({label})")
            await message.channel.send(f"🪙 Đồng xu ra **{label}**! **{uname}** thắng **+{bet_val:,} xu {COIN_ICON}** → **{bal:,} xu {COIN_ICON}**.")
        else:
            await asyncio.to_thread(record_tx, uid, "bet", -bet_val, bal, f"Thua tung xu ({label})")
            await message.channel.send(f"🪙 Đồng xu ra **{label}**! **{uname}** thua **-{bet_val:,} xu {COIN_ICON}** → **{bal:,} xu {COIN_ICON}**.")
        return True

    if cmd == "staixiu":
        cid = int(getattr(message.channel, "id", 0))
        view = _make_taixiu_view(message.channel)
        if not args:
            rs = _TAIXIU_ROUNDS.get(cid)
            txt = _build_taixiu_panel_text(rs)
            if view is not None:
                await message.channel.send(txt, view=view)
            else:
                await message.channel.send(txt)
            return True
        pick = _normalize_taixiu_pick(args[0])
        bet_val = _parse_bet_token(args[1]) if len(args) >= 2 else None
        if pick is None or not bet_val:
            await message.channel.send(
                "⚠️ Cú pháp: `staixiu` (mở bảng bấm nút) hoặc `staixiu <tai|xiu|chan|le|3..18> <số_xu>`."
            )
            return True
        _ok, msg, rs = await _place_taixiu_bet(message.channel, uid, uname, pick, bet_val)
        if view is not None and _ok:
            await message.channel.send(msg, view=view)
        else:
            await message.channel.send(msg)
        return True

    if cmd == "sid":
        if not args:
            await message.channel.send("⚠️ Cú pháp: `sid <mã_phiên>` (ví dụ: `sid 7az6se`).")
            return True
        info = await asyncio.to_thread(get_round_info, args[0])
        if not info:
            await message.channel.send(f"🔍 Không tìm thấy phiên chơi có mã `{args[0]}`.")
            return True
        try:
            dice = json.loads(info.get("dice_json") or "[]")
            bets = json.loads(info.get("bets_json") or "{}")
        except Exception:
            dice, bets = [], {}
        d_str = "-".join(str(x) for x in dice)
        lines = [
            f"🧾 **Chi tiết phiên Tài Xỉu `{info['round_id']}`** ({info['created_at']})",
            f"• Kết quả: `{d_str}` = **{info['total']}** ({info['result_summary']})",
            f"• Người tham gia ({len(bets)}):",
        ]
        for b in list(bets.values())[:10]:
            lines.append(f"  - **{b.get('name', '?')}**: {_pick_label(b.get('pick', ''))} ({int(b.get('amount', 0)):,} xu)")
        await message.channel.send("\n".join(lines)[:1900])
        return True

    if cmd in ("smotk", "smotaikhoan"):
        _, reply = await asyncio.to_thread(open_bank_account, uid, uname)
        await message.channel.send(reply)
        return True

    if cmd in ("snganhang", "sbank", "snh"):
        _, reply = await asyncio.to_thread(get_bank_status, uid, uname)
        await message.channel.send(reply)
        return True

    if cmd in ("sgui", "sguitien", "sdeposit"):
        if not args:
            await message.channel.send("⚠️ Cú pháp: `sgui <số_xu|all>`.")
            return True
        _, reply = await asyncio.to_thread(bank_deposit, uid, uname, args[0])
        await message.channel.send(reply)
        return True

    if cmd in ("srut", "sruttien", "swithdraw"):
        if not args:
            await message.channel.send("⚠️ Cú pháp: `srut <số_xu|all>`.")
            return True
        _, reply = await asyncio.to_thread(bank_withdraw, uid, uname, args[0])
        await message.channel.send(reply)
        return True

    if cmd in ("svay", "svaytien", "sborrow"):
        if not args:
            await message.channel.send("⚠️ Cú pháp: `svay <số_xu>`.")
            return True
        _, reply = await asyncio.to_thread(bank_borrow, uid, uname, args[0])
        await message.channel.send(reply)
        return True

    if cmd in ("strano", "stra", "srepay"):
        if not args:
            await message.channel.send("⚠️ Cú pháp: `strano <số_xu|all>`.")
            return True
        _, reply = await asyncio.to_thread(bank_repay, uid, uname, args[0])
        await message.channel.send(reply)
        return True

    if cmd in ("sbxh", "sbxhxu", "stopxu", "sbxhfish", "sbxhstreak", "sbxhsanthu", "sbxhcc", "sbxhticket"):
        bmap = {
            "sbxhfish": "fish",
            "sbxhstreak": "streak",
            "sbxhsanthu": "hunt",
            "sbxhcc": "chop",
            "sbxhticket": "ticket",
        }
        btype = bmap.get(cmd, "xu")
        title, rows = await asyncio.to_thread(get_leaderboard_by_type, btype, 10)
        if not rows:
            await message.channel.send("📊 Chưa có dữ liệu xếp hạng cho mục này.")
            return True
        lines = [title]
        for idx, (dname, val_txt) in enumerate(rows, 1):
            lines.append(f"{idx}. **{dname}** — {val_txt}")
        await message.channel.send("\n".join(lines))
        return True

    if cmd == "splace":
        reply = await asyncio.to_thread(get_user_rank_place, uid, uname)
        await message.channel.send(reply)
        return True

    if cmd in ("spc", "sstats", "stk"):
        reply = await asyncio.to_thread(get_profile_card_text, uid, uname)
        await message.channel.send(reply)
        return True

    if cmd == "sbio":
        bio_text = clean[len(parts[0]):].strip()
        _, reply = await asyncio.to_thread(set_user_bio, uid, uname, bio_text)
        await message.channel.send(reply)
        return True

    if cmd in ("scap", "slevel", "srank"):
        act = await asyncio.to_thread(get_user_activity, uid)
        lvl = int(act["level"])
        xp = int(act["xp"])
        need = _xp_for_next_level(lvl)
        tier = _resolve_tier_for_level(lvl)
        await message.channel.send(
            f"{tier['emoji']} **{uname}** — **Lv.{lvl}** | **{tier['title']}** ({tier.get('label', '')})\n"
            f"• XP: **{xp} / {need}** • Tin nhắn sôi nổi: **{int(act['msg_count'])}**\n"
            f"• Quyền lợi: {tier.get('perks', '')}"
        )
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
                lines.append(f"• 🏆 **{p_name}** ({_pick_label(p_pick)}) thắng **+{profit:,} xu {COIN_ICON}** → **{bal:,} xu {COIN_ICON}**")
            else:
                w_after = await asyncio.to_thread(get_or_create_wallet, p_uid, p_name)
                await asyncio.to_thread(_bump_game_stat, p_uid, p_name, taixiu_losses=1, total_lost=p_bet)
                lines.append(f"• ❌ **{p_name}** ({_pick_label(p_pick)}) thua **-{p_bet:,} xu {COIN_ICON}** → **{int(w_after['balance']):,} xu {COIN_ICON}**")
        lines.append(f"⏳ *Giãn cách **15 giây** trước khi mở phiên mới • Tra cứu lại: `sid {rid}`.*")
        await channel.send("\n".join(lines))
    except Exception as tx_round_err:
        _log.info("%s", f'[TAIXIU] Lỗi phiên round={round_no} channel={cid}: {tx_round_err}')
        _TAIXIU_ROUNDS.pop(cid, None)
        _TAIXIU_COOLDOWN_UNTIL[cid] = time.monotonic() + _TAIXIU_COOLDOWN_SEC

# Re-export từ community_activity.py (tương thích ngược)
from community.community_activity import (  # noqa: E402,F401
    _resolve_tier_for_level,
    get_activity_leaderboard,
    get_user_activity,
    process_hall_of_fame_activity,
    record_chat_activity,
    SectButtonPanelView,
    send_sect_button_panel,
)
