"""Điều phối lệnh kinh tế dạng dispatch map tách từ community/community_features.py."""
from __future__ import annotations

from typing import Any, Awaitable, Callable

_HandlerFn = Callable[[Any, Any, str, list[str], int, str, str, str], Awaitable[bool]]


async def _handle_wallet_and_quests(cf: Any, message: Any, cmd: str, args: list[str], uid: int, uname: str, content: str, low_cmd: str) -> bool:
    discord = getattr(cf, 'discord')
    COIN_ICON = getattr(cf, 'COIN_ICON')
    claim_first_login_event = getattr(cf, 'claim_first_login_event')
    claim_daily = getattr(cf, 'claim_daily')
    record_tx = getattr(cf, 'record_tx')
    get_or_create_wallet = getattr(cf, 'get_or_create_wallet')
    get_game_stats = getattr(cf, 'get_game_stats')
    get_tx_history = getattr(cf, 'get_tx_history')
    claim_daily_quest_reward = getattr(cf, 'claim_daily_quest_reward')
    get_daily_quests = getattr(cf, 'get_daily_quests')
    _resolve_tier_for_level = getattr(cf, '_resolve_tier_for_level')
    asyncio = getattr(cf, 'asyncio')
    get_user_activity = getattr(cf, 'get_user_activity')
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

    return False


async def _handle_gathering_and_collection(cf: Any, message: Any, cmd: str, args: list[str], uid: int, uname: str, content: str, low_cmd: str) -> bool:
    discord = getattr(cf, 'discord')
    COIN_ICON = getattr(cf, 'COIN_ICON')
    BegDonateView = getattr(cf, 'BegDonateView')
    do_fishing = getattr(cf, 'do_fishing')
    do_mining = getattr(cf, 'do_mining')
    do_hunting = getattr(cf, 'do_hunting')
    do_logging = getattr(cf, 'do_logging')
    build_collection_embed = getattr(cf, 'build_collection_embed')
    do_smelting = getattr(cf, 'do_smelting')
    get_cooldowns_status = getattr(cf, 'get_cooldowns_status')
    get_game_stats = getattr(cf, 'get_game_stats')
    sell_category = getattr(cf, 'sell_category')
    _log = getattr(cf, '_log')
    asyncio = getattr(cf, 'asyncio')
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

    return False


async def _handle_gear_shop_and_inv(cf: Any, message: Any, cmd: str, args: list[str], uid: int, uname: str, content: str, low_cmd: str) -> bool:
    COIN_ICON = getattr(cf, 'COIN_ICON')
    get_inventory = getattr(cf, 'get_inventory')
    buy_item = getattr(cf, 'buy_item')
    sell_item = getattr(cf, 'sell_item')
    _find_shop_item = getattr(cf, '_find_shop_item')
    asyncio = getattr(cf, 'asyncio')
    get_shop_items_config = getattr(cf, 'get_shop_items_config')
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

    return False


async def _handle_social_and_minigames(cf: Any, message: Any, cmd: str, args: list[str], uid: int, uname: str, content: str, low_cmd: str) -> bool:
    COIN_ICON = getattr(cf, 'COIN_ICON')
    transfer_coins = getattr(cf, 'transfer_coins')
    get_or_create_wallet = getattr(cf, 'get_or_create_wallet')
    record_tx = getattr(cf, 'record_tx')
    atomic_spend_coins = getattr(cf, 'atomic_spend_coins')
    add_coins = getattr(cf, 'add_coins')
    get_round_info = getattr(cf, 'get_round_info')
    _TAIXIU_ROUNDS = getattr(cf, '_TAIXIU_ROUNDS')
    _build_taixiu_panel_text = getattr(cf, '_build_taixiu_panel_text')
    _make_taixiu_view = getattr(cf, '_make_taixiu_view')
    _normalize_taixiu_pick = getattr(cf, '_normalize_taixiu_pick')
    _parse_bet_token = getattr(cf, '_parse_bet_token')
    _pick_label = getattr(cf, '_pick_label')
    _place_taixiu_bet = getattr(cf, '_place_taixiu_bet')
    asyncio = getattr(cf, 'asyncio')
    json = getattr(cf, 'json')
    random = getattr(cf, 'random')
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

    return False


async def _handle_bank_and_rankings(cf: Any, message: Any, cmd: str, args: list[str], uid: int, uname: str, content: str, low_cmd: str) -> bool:
    get_leaderboard_by_type = getattr(cf, 'get_leaderboard_by_type')
    get_user_rank_place = getattr(cf, 'get_user_rank_place')
    get_profile_card_text = getattr(cf, 'get_profile_card_text')
    set_user_bio = getattr(cf, 'set_user_bio')
    _resolve_tier_for_level = getattr(cf, '_resolve_tier_for_level')
    _xp_for_next_level = getattr(cf, '_xp_for_next_level')
    asyncio = getattr(cf, 'asyncio')
    bank_borrow = getattr(cf, 'bank_borrow')
    bank_deposit = getattr(cf, 'bank_deposit')
    bank_repay = getattr(cf, 'bank_repay')
    bank_withdraw = getattr(cf, 'bank_withdraw')
    get_bank_status = getattr(cf, 'get_bank_status')
    get_user_activity = getattr(cf, 'get_user_activity')
    open_bank_account = getattr(cf, 'open_bank_account')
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
        clean = (content or '').strip()
        parts = clean.split()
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
    return False


_DISPATCH_TABLE: dict[str, _HandlerFn] = {}
for _c in (
    "strogiup", "strogiúp", "shelp", "smenu", "skinhte", "sgame", "s",
    "stanthu", "sstart", "sgs", "sdiemdanh", "sdaily",
    "svi", "sxu", "sbalance", "sbal", "sstreak", "sticket",
    "sls", "slichsu", "snv", "squest",
):
    _DISPATCH_TABLE[_c] = _handle_wallet_and_quests

for _c in (
    "sanxin", "scauca", "sfishing", "sfish", "sdaomo", "smine", "smining",
    "ssanthu", "schatcay", "sbosuutam", "sbst", "ssuutam", "strungbay",
    "sluyenkim", "scd", "stkcauca", "sbanca", "sbanmo", "sbanthu", "sbango",
):
    _DISPATCH_TABLE[_c] = _handle_gathering_and_collection

for _c in (
    "sore", "smo", "squang", "sthu", "sgo", "svukhi", "sriu", "spet", "sitem",
    "scuahang", "sshop", "sshopban", "smua", "sbuy", "sban", "ssell", "stui", "skho", "sinv",
):
    _DISPATCH_TABLE[_c] = _handle_gear_shop_and_inv

for _c in ("stangxu", "sgive", "stungxu", "staixiu", "sid"):
    _DISPATCH_TABLE[_c] = _handle_social_and_minigames

for _c in (
    "smotk", "smotaikhoan", "snganhang", "sbank", "snh",
    "sgui", "sguitien", "sdeposit", "srut", "sruttien", "swithdraw",
    "svay", "svaytien", "sborrow", "strano", "stra", "srepay",
    "sbxh", "sbxhxu", "stopxu", "sbxhfish", "sbxhstreak", "sbxhsanthu", "sbxhcc", "sbxhticket",
    "splace", "spc", "sstats", "stk", "sbio", "scap", "slevel", "srank",
):
    _DISPATCH_TABLE[_c] = _handle_bank_and_rankings


async def dispatch_economy_command(
    cf: Any, message: Any, cmd: str, args: list[str], uid: int, uname: str, content: str, low_cmd: str
) -> bool:
    handler = _DISPATCH_TABLE.get(cmd)
    if handler is not None:
        return await handler(cf, message, cmd, args, uid, uname, content, low_cmd)
    return False
