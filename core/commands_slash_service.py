"""Đăng ký slash commands chia nhóm từ core/commands.py (giữ register_slash_commands < 30 dòng)."""
from __future__ import annotations

from typing import Any

from shared.logger_setup import get_logger

_log = get_logger("commands_slash_service")

try:
    import discord
    from discord import app_commands
except ImportError:
    discord = None
    app_commands = None


def _register_info_and_ai(cmd_mod: Any, tree: Any) -> None:
    discord = getattr(cmd_mod, 'discord')
    app_commands = getattr(cmd_mod, 'app_commands')
    KnowledgePaginationView = getattr(cmd_mod, 'KnowledgePaginationView')
    MAX_KNOWLEDGE_ITEMS = getattr(cmd_mod, 'MAX_KNOWLEDGE_ITEMS')
    _paginate_lines = getattr(cmd_mod, '_paginate_lines')
    asyncio = getattr(cmd_mod, 'asyncio')
    format_relevant_knowledge = getattr(cmd_mod, 'format_relevant_knowledge')
    generate_reply_sync = getattr(cmd_mod, 'generate_reply_sync')
    get_characters_config = getattr(cmd_mod, 'get_characters_config')
    get_events_data = getattr(cmd_mod, 'get_events_data')
    list_knowledge = getattr(cmd_mod, 'list_knowledge')
    random = getattr(cmd_mod, 'random')
    re = getattr(cmd_mod, 're')
    search_historical_context = getattr(cmd_mod, 'search_historical_context')
    @tree.command(name="tim_thu", description="Tìm tọa độ / thông tin thú cưng, trân thú hoặc tri thức trong kho Linh Lung")
    @app_commands.describe(tu_khoa="Tên thú, địa điểm hoặc từ khóa cần tìm")
    async def slash_tim_thu(interaction, tu_khoa: str):
        q = (tu_khoa or "").strip().lower()
        all_k = await asyncio.to_thread(list_knowledge, MAX_KNOWLEDGE_ITEMS)
        tokens = [t for t in re.split(r"\s+", q) if t]
        matches = []
        for x in all_k:
            subj = str(x.get("subject", "")).strip()
            fact = str(x.get("fact", "")).strip()
            blob = f"{subj} {fact}".lower()
            if all(t in blob for t in tokens):
                matches.append(f"• `#{x.get('id')}` **{subj}**: {fact}" if subj else f"• `#{x.get('id')}` {fact}")
        if not matches:
            await interaction.response.send_message(f"🔍 Không tìm thấy mục nào khớp với `{tu_khoa}`.", ephemeral=True)
            return
        pages = _paginate_lines(matches)
        if len(pages) == 1:
            emb = discord.Embed(title=f"🐾 Kết quả `{tu_khoa}` ({len(matches)} mục)", description=pages[0], color=0x5865F2)
            await interaction.response.send_message(embed=emb)
        else:
            view = KnowledgePaginationView(pages, f"🐾 Kết quả `{tu_khoa}` ({len(matches)} mục)", interaction.user.id)
            await interaction.response.send_message(embed=view.build_embed(), view=view)

    @tree.command(name="bang_quynh", description="Xem danh sách tọa độ Côn Lôn Băng Quỳnh có phân trang")
    async def slash_bang_quynh(interaction):
        all_k = await asyncio.to_thread(list_knowledge, MAX_KNOWLEDGE_ITEMS)
        bq_lines, seen = [], set()
        for x in all_k:
            subj = str(x.get("subject", "")).strip()
            fact = str(x.get("fact", "")).strip()
            if "băng quỳnh" in f"{subj} {fact}".lower():
                line = f"• **{subj}**: {fact}" if subj else f"• {fact}"
                if line not in seen:
                    seen.add(line)
                    bq_lines.append(line)
        if not bq_lines:
            await interaction.response.send_message("❄️ Chưa có dữ liệu Băng Quỳnh trong kho tri thức.", ephemeral=True)
            return
        pages = _paginate_lines(bq_lines)
        if len(pages) == 1:
            emb = discord.Embed(title=f"❄️ Côn Lôn Băng Quỳnh ({len(bq_lines)} mục)", description=pages[0], color=0x5865F2)
            await interaction.response.send_message(embed=emb)
        else:
            view = KnowledgePaginationView(pages, f"❄️ Côn Lôn Băng Quỳnh ({len(bq_lines)} mục)", interaction.user.id)
            await interaction.response.send_message(embed=view.build_embed(), view=view)

    @tree.command(name="su_kien", description="Xem lịch sự kiện bang Linh Lung sắp tới")
    async def slash_su_kien(interaction):
        ev_data = get_events_data()
        lines = []
        bc = ev_data.get("bangchien") or {}
        if bc:
            lines.append(f"• **Bang Chiến**: Thứ 7 hằng tuần lúc `{int(bc.get('start_hour', 19)):02d}:{int(bc.get('start_minute', 55)):02d}`")
        for ev in (ev_data.get("GUILD_REMINDER_EVENTS") or []):
            if not isinstance(ev, dict):
                continue
            eid = str(ev.get("id", "")).strip()
            at_s = str(ev.get("at", "")).strip()
            when_s = ", ".join(ev.get("dates") or ev.get("days") or ["Hằng ngày"])
            topic_s = str(ev.get("free_chat_topic") or eid).strip()
            lines.append(f"• **{topic_s}** (`{eid}`): `{at_s}` — {when_s}")
        body = "\n".join(lines) if lines else "Chưa có sự kiện nào được cấu hình."
        emb = discord.Embed(title="📅 Lịch sự kiện Bang Linh Lung", description=body[:3900], color=0x57F287)
        await interaction.response.send_message(embed=emb)

    @tree.command(name="hoi_ai", description="Hỏi trực tiếp Jessica hoặc Mị Tỷ về game, bang hội hoặc mẹo chơi")
    @app_commands.describe(cau_hoi="Nội dung bạn muốn hỏi", nhan_vat="Chọn Jessica hoặc Mị Tỷ (mặc định ngẫu nhiên)")
    @app_commands.choices(nhan_vat=[
        app_commands.Choice(name="Jessica", value="char_1"),
        app_commands.Choice(name="Mị Tỷ", value="char_2"),
    ])
    async def slash_hoi_ai(interaction, cau_hoi: str, nhan_vat: str | None = None):
        await interaction.response.defer(thinking=True)
        chars = get_characters_config()["characters"]
        ck = nhan_vat if nhan_vat in chars else random.choice(["char_1", "char_2"])
        stopwords = get_characters_config()["VN_STOPWORDS"]
        k_ctx = await asyncio.to_thread(format_relevant_knowledge, cau_hoi, stopwords, 5)
        arch_ctx = await asyncio.to_thread(search_historical_context, cau_hoi, stopwords)
        sender_name = getattr(interaction.user, "display_name", None) or interaction.user.name
        inst = f"Thành viên '{sender_name}' hỏi qua lệnh Slash: \"{cau_hoi}\". Hãy trả lời tự nhiên, đúng trọng tâm và đúng tính cách nhân vật."
        try:
            reply_txt = await asyncio.to_thread(
                generate_reply_sync, ck, inst, True, arch_ctx, k_ctx, "", None
            )
        except Exception as e:
            _log.warning("Lỗi gọi AI cho lệnh /hoi_ai: %s", e, exc_info=True)
            reply_txt = "⚠️ Hiện chưa thể phản hồi ngay. Vui lòng thử lại sau ít phút nhé!"
        final_reply = (reply_txt or "").strip() or "Hiện mình chưa nghĩ ra câu trả lời phù hợp, bạn hỏi rõ hơn giúp mình nhé!"
        await interaction.followup.send(f"**{chars[ck]['name']}**: {final_reply[:1900]}")

    # ==========================================================================
    # SLASH COMMANDS MỞ RỘNG (BẢN V4 — ĐẦY ĐỦ KINH TẾ, VINH DANH & QUẢN TRỊ)
    # ==========================================================================
    @tree.command(name="tro_giup", description="Xem toàn bộ lệnh / và lệnh kinh tế ảo s/S của Linh Lung Bot")
    async def slash_tro_giup(interaction):
        emb = discord.Embed(
            title="📖 Danh sách lệnh Linh Lung AI Bot v4",
            description=(
                "**Tra cứu & AI**\n"
                "`/tim_thu` • `/bang_quynh` • `/su_kien` • `/hoi_ai` • `/cap` • `/bxh_chat`\n\n"
                "**Kinh tế ảo & Cửa hàng** *(dùng được cả tiền tố `s`/`S` ở Giải trí đường)*\n"
                "`/diem_danh` (`sdiemdanh`) • `/vi` (`svi`) • `/an_xin` (`sanxin`) • `/tang_xu` (`stangxu`)\n"
                "`/cau_ca` (`scauca`) • `/dao_mo` (`sdaomo`) • `/cua_hang` (`scuahang`)\n"
                "`/mua` (`smua`) • `/ban` (`sban`) • `/tui` (`stui`) • `schatcay` • `sbosuutam` (`sbst`) • `/bxh_xu` (`sbxh`)\n"
                "Ngân hàng: `/mo_tk` (`smotk`) • `/ngan_hang` (`snganhang`) • `/gui_tien` (`sgui`) • `/rut_tien` (`srut`) • `/vay_tien` (`svay`) • `/tra_no` (`strano`)\n"
                "Minigame chat nhanh: `stungxu <ngua|sap> <số>` • `staixiu <tai|xiu> <số>`\n\n"
                "**Quản trị (yêu cầu quyền)**\n"
                "`/setup_luu_phai` • `/channels` • `/sync_baodanh` • `sghim` • `sforget` • `ssynclog`"
            ),
            color=0x0F766E,
        )
        await interaction.response.send_message(embed=emb, ephemeral=True)

    @tree.command(name="cap", description="Xem Level, XP, bậc Đài Vinh Danh và quyền lợi hiện tại")
    @app_commands.describe(thanh_vien="Thành viên cần xem (để trống để xem của bạn)")
    async def slash_cap(interaction, thanh_vien: discord.Member | None = None):
        from community.community_features import _resolve_tier_for_level, _xp_for_next_level, get_user_activity
        target = thanh_vien or interaction.user
        t_name = getattr(target, "display_name", None) or target.name
        act = await asyncio.to_thread(get_user_activity, str(target.id))
        lvl = int(act.get("level", 0))
        xp = int(act.get("xp", 0))
        need = _xp_for_next_level(lvl)
        tier = _resolve_tier_for_level(lvl)
        emb = discord.Embed(
            title=f"{tier.get('emoji', '🌱')} {t_name} — Level {lvl}",
            description=(
                f"**Bậc Đài Vinh Danh:** {tier.get('title')} ({tier.get('label', '')})\n"
                f"**XP:** `{xp} / {need}` • **Tin nhắn sôi nổi:** `{int(act.get('msg_count', 0))}`\n"
                f"**Quyền lợi:** {tier.get('perks', '')}"
            ),
            color=0x1E3A5F,
        )
        await interaction.response.send_message(embed=emb)

    @tree.command(name="bxh_chat", description="Xem top 10 thành viên sôi nổi nhất Đài Vinh Danh")
    async def slash_bxh_chat(interaction):
        from community.community_features import _resolve_tier_for_level, get_activity_leaderboard
        rows = await asyncio.to_thread(get_activity_leaderboard, 10)
        if not rows:
            await interaction.response.send_message("📊 Chưa có dữ liệu hoạt động Chat chung.", ephemeral=True)
            return
        lines = []
        for idx, r in enumerate(rows, 1):
            t = _resolve_tier_for_level(int(r.get("level", 0)))
            lines.append(f"**{idx}.** {t.get('emoji', '🌱')} **{r['display_name']}** — **Lv.{int(r['level'])}** ({int(r['msg_count'])} tin)")
        await interaction.response.send_message(embed=discord.Embed(title="🏅 Bảng xếp hạng Đài Vinh Danh", description="\n".join(lines), color=0xD97706))



def _register_wallet_and_gathering(cmd_mod: Any, tree: Any) -> None:
    app_commands = getattr(cmd_mod, 'app_commands')
    asyncio = getattr(cmd_mod, 'asyncio')
    @tree.command(name="diem_danh", description="Điểm danh nhận Ngân phiếu hằng ngày (có thưởng chuỗi liên tiếp)")
    async def slash_diem_danh(interaction):
        from community.community_features import claim_daily
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        ok, reward, new_bal, streak = await asyncio.to_thread(claim_daily, str(interaction.user.id), uname)
        if not ok:
            await interaction.response.send_message(f"⏰ Hôm nay bạn đã điểm danh rồi! Số dư hiện tại: **{new_bal:,} Ngân phiếu**.", ephemeral=True)
        else:
            await interaction.response.send_message(f"🎁 **{uname}** nhận **+{reward:,} Ngân phiếu** (chuỗi **{streak} ngày**) → Tổng: **{new_bal:,} Ngân phiếu**.")

    @tree.command(name="vi", description="Xem số dư Ngân phiếu, chuỗi điểm danh và cấp độ của bạn")
    async def slash_vi(interaction):
        from community.community_features import _resolve_tier_for_level, get_or_create_wallet, get_user_activity
        from economy.economy_plus import NGANPHIEU_ICON
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        w = await asyncio.to_thread(get_or_create_wallet, str(interaction.user.id), uname)
        act = await asyncio.to_thread(get_user_activity, str(interaction.user.id))
        tier = _resolve_tier_for_level(int(act.get("level", 0)))
        await interaction.response.send_message(
            f"💰 Ví của **{uname}**: **{int(w['balance']):,} {NGANPHIEU_ICON} Ngân phiếu** | Chuỗi điểm danh: **{int(w['streak'])} ngày**\n"
            f"{tier.get('emoji', '🌱')} Cấp độ: **Lv.{act['level']}** ({tier.get('title')})"
        )

    @tree.command(name="an_xin", description="Kêu gọi thành viên khác tặng Ngân phiếu (kèm nút tặng nhanh)")
    async def slash_an_xin(interaction):
        from community.community_features import BegDonateView
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        await interaction.response.send_message(
            f"🥣 <@{interaction.user.id}> đang chìa bát xin Ngân phiếu ngoài cổng Tiên Phủ!\n"
            f"Bấm nút bên dưới hoặc gõ `/tang_xu` (`stangxu <@{interaction.user.id}> <số>`) để tiếp sức nhé!",
            view=BegDonateView(interaction.user.id, uname),
        )

    @tree.command(name="tang_xu", description="Tặng Ngân phiếu cho một thành viên khác")
    @app_commands.describe(nguoi_nhan="Thành viên nhận Ngân phiếu", so_xu="Số Ngân phiếu muốn tặng")
    async def slash_tang_xu(interaction, nguoi_nhan: discord.Member, so_xu: int):
        from community.community_features import transfer_coins
        from_name = getattr(interaction.user, "display_name", None) or interaction.user.name
        to_name = getattr(nguoi_nhan, "display_name", None) or nguoi_nhan.name
        _, msg = await asyncio.to_thread(transfer_coins, str(interaction.user.id), from_name, str(nguoi_nhan.id), to_name, int(so_xu))
        await interaction.response.send_message(msg)

    @tree.command(name="cau_ca", description="Câu cá kiếm Ngân phiếu (giãn cách 5 phút, nâng cần câu trong /cua_hang)")
    async def slash_cau_ca(interaction):
        from community.community_features import do_fishing
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        ok, reply = await asyncio.to_thread(do_fishing, str(interaction.user.id), uname)
        await interaction.response.send_message(reply, ephemeral=not ok)

    @tree.command(name="dao_mo", description="Đào mỏ kiếm quặng & linh thạch (giãn cách 7 phút)")
    async def slash_dao_mo(interaction):
        from community.community_features import do_mining
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        ok, reply = await asyncio.to_thread(do_mining, str(interaction.user.id), uname)
        await interaction.response.send_message(reply, ephemeral=not ok)



def _register_shop_and_bank(cmd_mod: Any, tree: Any) -> None:
    discord = getattr(cmd_mod, 'discord')
    app_commands = getattr(cmd_mod, 'app_commands')
    asyncio = getattr(cmd_mod, 'asyncio')
    @tree.command(name="cua_hang", description="Xem cửa hàng công cụ và bảng giá thu mua cá/quặng")
    async def slash_cua_hang(interaction):
        from core.config import get_shop_items_config
        cfg = get_shop_items_config()
        lines = ["**Công cụ nâng cấp (`/mua <ma_vat_pham>`):**"]
        for t in cfg.get("tools") or []:
            lines.append(f"• {t['emoji']} **{t['name']}** (`{t['id']}`) — **{int(t['price']):,} Ngân phiếu** — {t['desc']}")
        lines.append("\n**Bảng giá thu mua (`/ban <ma|all>`):**")
        lines.append("• Cá: " + " | ".join(f"{x['emoji']} `{x['id']}`: **{x['sell_price']}**" for x in (cfg.get("fish") or [])))
        lines.append("• Quặng: " + " | ".join(f"{x['emoji']} `{x['id']}`: **{x['sell_price']}**" for x in (cfg.get("ores") or [])))
        await interaction.response.send_message(embed=discord.Embed(title="🏪 Cửa Hàng Giải Trí Đường", description="\n".join(lines)[:4000], color=0x0F766E))

    @tree.command(name="mua", description="Mua công cụ hoặc bùa may mắn từ cửa hàng")
    @app_commands.describe(ma_vat_pham="Mã vật phẩm (xem ở /cua_hang)", so_luong="Số lượng cần mua")
    async def slash_mua(interaction, ma_vat_pham: str, so_luong: int = 1):
        from community.community_features import buy_item
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        _, reply = await asyncio.to_thread(buy_item, str(interaction.user.id), uname, ma_vat_pham, max(1, int(so_luong)))
        await interaction.response.send_message(reply)

    @tree.command(name="ban", description="Bán cá hoặc quặng trong túi đồ lấy Ngân phiếu (nhập 'all' để bán hết)")
    @app_commands.describe(ma_vat_pham="Mã cá/quặng hoặc nhập all để bán hết", so_luong="Số lượng (để trống = bán hết loại đó)")
    async def slash_ban(interaction, ma_vat_pham: str, so_luong: int | None = None):
        from community.community_features import sell_item
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        _, reply = await asyncio.to_thread(sell_item, str(interaction.user.id), uname, ma_vat_pham, so_luong)
        await interaction.response.send_message(reply)

    @tree.command(name="tui", description="Xem túi đồ cá, quặng và công cụ đang sở hữu")
    async def slash_tui(interaction):
        from community.community_features import _find_shop_item, get_inventory
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        inv = await asyncio.to_thread(get_inventory, str(interaction.user.id))
        if not inv:
            await interaction.response.send_message("🎒 Túi đồ của bạn đang trống. Hãy thử `/cau_ca`, `/dao_mo` hoặc `/cua_hang`!", ephemeral=True)
            return
        lines = []
        for iid, q in sorted(inv.items()):
            _, meta = _find_shop_item(iid)
            lines.append(f"• {meta['emoji']} **{meta['name']}** (`{iid}`) × **{q}**" if meta else f"• `{iid}` × **{q}**")
        await interaction.response.send_message(embed=discord.Embed(title=f"🎒 Túi đồ của {uname}", description="\n".join(lines)[:4000], color=0x5865F2))

    @tree.command(name="mo_tk", description="Mở tài khoản ngân hàng (lãi gửi 2%/ngày, hạn mức vay 1.000 Ngân phiếu)")
    async def slash_mo_tk(interaction):
        from community.community_features import open_bank_account
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        _, reply = await asyncio.to_thread(open_bank_account, str(interaction.user.id), uname)
        await interaction.response.send_message(reply)

    @tree.command(name="ngan_hang", description="Xem số dư tiền gửi, lãi tích lũy và dư nợ ngân hàng")
    async def slash_ngan_hang(interaction):
        from community.community_features import get_bank_status
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        _, reply = await asyncio.to_thread(get_bank_status, str(interaction.user.id), uname)
        await interaction.response.send_message(reply)

    @tree.command(name="gui_tien", description="Gửi Ngân phiếu vào ngân hàng hưởng lãi suất +2%/ngày")
    @app_commands.describe(so_xu="Số Ngân phiếu cần gửi hoặc gõ 'all' để gửi hết")
    async def slash_gui_tien(interaction, so_xu: str):
        from community.community_features import bank_deposit
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        ok, reply = await asyncio.to_thread(bank_deposit, str(interaction.user.id), uname, so_xu)
        await interaction.response.send_message(reply, ephemeral=not ok)

    @tree.command(name="rut_tien", description="Rút Ngân phiếu từ ngân hàng về ví")
    @app_commands.describe(so_xu="Số Ngân phiếu cần rút hoặc gõ 'all' để rút hết")
    async def slash_rut_tien(interaction, so_xu: str):
        from community.community_features import bank_withdraw
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        ok, reply = await asyncio.to_thread(bank_withdraw, str(interaction.user.id), uname, so_xu)
        await interaction.response.send_message(reply, ephemeral=not ok)

    @tree.command(name="vay_tien", description="Vay Ngân phiếu từ ngân hàng (tối đa 1.000 Ngân phiếu, lãi vay 5%/ngày)")
    @app_commands.describe(so_xu="Số Ngân phiếu cần vay")
    async def slash_vay_tien(interaction, so_xu: int):
        from community.community_features import bank_borrow
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        ok, reply = await asyncio.to_thread(bank_borrow, str(interaction.user.id), uname, so_xu)
        await interaction.response.send_message(reply, ephemeral=not ok)

    @tree.command(name="tra_no", description="Trả nợ vay ngân hàng")
    @app_commands.describe(so_xu="Số Ngân phiếu trả nợ hoặc gõ 'all' để trả tối đa")
    async def slash_tra_no(interaction, so_xu: str):
        from community.community_features import bank_repay
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        ok, reply = await asyncio.to_thread(bank_repay, str(interaction.user.id), uname, so_xu)
        await interaction.response.send_message(reply, ephemeral=not ok)

    @tree.command(name="bxh_xu", description="Xem top 10 phú hộ giàu nhất Giải Trí Đường")
    async def slash_bxh_xu(interaction):
        from community.community_features import get_economy_leaderboard
        rows = await asyncio.to_thread(get_economy_leaderboard, 10)
        if not rows:
            await interaction.response.send_message("📊 Chưa có dữ liệu ví Ngân phiếu nào.", ephemeral=True)
            return
        lines = [f"**{idx}.** **{r['display_name']}** — **{int(r['balance']):,} Ngân phiếu**" for idx, r in enumerate(rows, 1)]
        await interaction.response.send_message(embed=discord.Embed(title="🏆 Phú Hộ Giải Trí Đường", description="\n".join(lines), color=0xF59E0B))



def _register_admin_slash(cmd_mod: Any, tree: Any) -> None:
    discord = getattr(cmd_mod, 'discord')
    REGISTER_CHANNEL_ID = getattr(cmd_mod, 'REGISTER_CHANNEL_ID')
    _parse_ingame_registration = getattr(cmd_mod, '_parse_ingame_registration')
    asyncio = getattr(cmd_mod, 'asyncio')
    format_member_roles_str = getattr(cmd_mod, 'format_member_roles_str')
    get_member_roles = getattr(cmd_mod, 'get_member_roles')
    has_admin_sync_permission = getattr(cmd_mod, 'has_admin_sync_permission')
    upsert_member_ingame = getattr(cmd_mod, 'upsert_member_ingame')
    @tree.command(name="setup_luu_phai", description="[Admin] Đăng bảng nút bấm 8 lưu phái vào kênh Lưu phái đường")
    async def slash_setup_luu_phai(interaction):
        if not has_admin_sync_permission(interaction.user):
            await interaction.response.send_message("⛔ Bạn không có quyền dùng lệnh này.", ephemeral=True)
            return
        from core.config import SECT_CHANNEL_ID
        from community.community_features import send_sect_button_panel
        target_ch = interaction.guild.get_channel(SECT_CHANNEL_ID) if (interaction.guild and SECT_CHANNEL_ID) else interaction.channel
        if target_ch is None:
            await interaction.response.send_message("⚠️ Không tìm thấy kênh Lưu phái đường.", ephemeral=True)
            return
        await send_sect_button_panel(target_ch)
        await interaction.response.send_message(f"✅ Đã đăng bảng nút bấm **8 lưu phái** tại <#{target_ch.id}>!", ephemeral=True)

    @tree.command(name="channels", description="[Admin] Kiểm tra cấu hình toàn bộ 13 kênh Discord")
    async def slash_channels(interaction):
        if not has_admin_sync_permission(interaction.user):
            await interaction.response.send_message("⛔ Bạn không có quyền dùng lệnh này.", ephemeral=True)
            return
        from core.config import get_channels_config
        ch_map = get_channels_config().get("channels") or {}
        lines = [f"• **{info.get('name', cid)}** (`{cid}`) — `{info.get('mode')}`" for cid, info in ch_map.items()]
        await interaction.response.send_message(embed=discord.Embed(title="📡 Cấu hình 13 kênh Linh Lung v4", description="\n".join(lines)[:4000], color=0x1E3A5F), ephemeral=True)

    @tree.command(name="sync_baodanh", description="[Admin] Quét lịch sử kênh Nhập môn báo danh để đồng bộ tên ingame")
    async def slash_sync_baodanh(interaction):
        if not has_admin_sync_permission(interaction.user):
            await interaction.response.send_message("⛔ Bạn không có quyền dùng lệnh này.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        reg_ch = interaction.guild.get_channel(REGISTER_CHANNEL_ID) if (interaction.guild and REGISTER_CHANNEL_ID) else None
        if reg_ch is None:
            await interaction.followup.send("⚠️ Không tìm thấy kênh Lưu phái đường.")
            return
        cnt = 0
        async for hist_msg in reg_ch.history(limit=100, oldest_first=True):
            if hist_msg.author.bot or hist_msg.webhook_id is not None:
                continue
            d_name = getattr(hist_msg.author, "display_name", None) or hist_msg.author.name
            ign = _parse_ingame_registration(hist_msg.content or "", d_name)
            if not ign:
                continue
            r_str = format_member_roles_str(get_member_roles(hist_msg.author))
            st, _, _ = await asyncio.to_thread(upsert_member_ingame, str(hist_msg.author.id), d_name, ign, r_str)
            if st != "invalid":
                cnt += 1
        await interaction.followup.send(f"📝 Đã đồng bộ **{cnt}** tên ingame từ <#{reg_ch.id}>.")

    @tree.command(name="setup_admin_panel", description="[Admin] Đăng/làm mới Bảng Điều Khiển Admin (Persistent View) tại kênh #cmd")
    async def slash_setup_admin_panel(interaction, lam_moi: bool = False):
        from core.admin_panel import is_admin_user, panel_status_text, publish_admin_panel, register_admin_panel_view
        if not is_admin_user(interaction.user):
            await interaction.response.send_message("⛔ Chỉ quản trị viên (ADMIN_USER_IDS) mới được đăng bảng điều khiển.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        client = getattr(interaction, "client", None)
        register_admin_panel_view(client)
        result = await publish_admin_panel(client, rebuild=bool(lam_moi))
        await interaction.followup.send(panel_status_text(result), ephemeral=True)

    @tree.command(
        name="setup_game_panel",
        description="[Admin] Đăng/làm mới Bảng Giải Trí Đường (Persistent View) tại kênh #Giải trí đường",
    )
    async def slash_setup_game_panel(interaction, lam_moi: bool = False):
        from core.admin_panel import is_admin_user

        from core.game_hub_panel import game_panel_status_text, publish_game_panel, register_game_hub_view

        if not is_admin_user(interaction.user):
            await interaction.response.send_message(
                "⛔ Chỉ quản trị viên mới được đăng bảng Giải Trí Đường.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        client = getattr(interaction, "client", None)
        register_game_hub_view(client)
        result = await publish_game_panel(client, rebuild=bool(lam_moi))
        await interaction.followup.send(game_panel_status_text(result), ephemeral=True)

    @tree.command(
        name="setup_lookup_panel",
        description="[Admin] Đăng/làm mới Bảng Tra Cứu (Persistent View) — mặc định LOOKUP_CHANNEL_ID",
    )
    async def slash_setup_lookup_panel(interaction, kenh: discord.TextChannel | None = None, lam_moi: bool = False):
        from core.admin_panel import is_admin_user

        from core.lookup_hub_panel import (
            lookup_panel_status_text,
            publish_lookup_panel,
            register_lookup_hub_view,
        )

        if not is_admin_user(interaction.user):
            await interaction.response.send_message(
                "⛔ Chỉ quản trị viên mới được đăng bảng Tra Cứu.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        client = getattr(interaction, "client", None)
        current_id = int(getattr(interaction, "channel_id", 0) or 0)
        target = int(getattr(kenh, "id", 0) or 0) or current_id
        register_lookup_hub_view(client)
        result = await publish_lookup_panel(
            client, channel_id=target, rebuild=bool(lam_moi), fallback_channel_id=current_id
        )
        await interaction.followup.send(lookup_panel_status_text(result), ephemeral=True)



def register_all_slash_commands(cmd_mod: Any, tree: Any) -> None:
    if cmd_mod.app_commands is None or cmd_mod.discord is None:
        return
    _register_info_and_ai(cmd_mod, tree)
    _register_wallet_and_gathering(cmd_mod, tree)
    _register_shop_and_bank(cmd_mod, tree)
    _register_admin_slash(cmd_mod, tree)
    _register_phase3_autocomplete_slash(cmd_mod, tree)


def autocomplete_ky_ngo_maps(current: str = "", limit: int = 25) -> list[str]:
    """Gợi ý tên bản đồ Kỳ Ngộ (khớp cả có dấu và không dấu)."""
    import json
    from pathlib import Path
    from services.fts_search import _strip_vn_accents
    from shared.config import KY_NGO_DIR

    needle = _strip_vn_accents(current or "")
    names: list[str] = []
    p = Path(KY_NGO_DIR)
    if p.is_dir():
        for fp in sorted(p.glob("*.json")):
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
                mname = str(data.get("map") or fp.stem).strip()
                aliases = " ".join(str(a) for a in (data.get("aliases") or []))
            except (OSError, json.JSONDecodeError, ValueError):
                mname = fp.stem
                aliases = ""
            if not needle or needle in _strip_vn_accents(mname) or needle in _strip_vn_accents(aliases):
                names.append(mname)
            if len(names) >= limit:
                break
    return names


def autocomplete_nhan_gian_maps(current: str = "", limit: int = 25) -> list[str]:
    """Gợi ý tên bản đồ Nhân Gian (khớp cả có dấu và không dấu)."""
    import json
    from pathlib import Path
    from services.fts_search import _strip_vn_accents
    from shared.config import NHAN_GIAN_DIR
    needle = _strip_vn_accents(current or "")
    names: list[str] = []
    p = Path(NHAN_GIAN_DIR)
    if p.is_dir():
        for fp in sorted(p.glob("*.json")):
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
                mname = str(data.get("map") or fp.stem).strip()
                aliases = " ".join(str(a) for a in (data.get("aliases") or []))
            except (OSError, json.JSONDecodeError, ValueError):
                mname = fp.stem
                aliases = ""
            if not needle or needle in _strip_vn_accents(mname) or needle in _strip_vn_accents(aliases):
                names.append(mname)
            if len(names) >= limit:
                break
    return names


def autocomplete_stock_symbols(current: str = "", limit: int = 25) -> list[str]:
    """Gợi ý mã cổ phiếu từ SQLite stock_market hoặc STOCK_CATALOG."""
    import sqlite3
    from services.db_core import _DB_LOCK, _connect

    needle = str(current or "").strip().lower()
    results: list[str] = []
    try:
        with _DB_LOCK:
            with _connect() as conn:
                rows = conn.execute("SELECT symbol, name FROM stock_market ORDER BY symbol ASC").fetchall()
                for r in rows:
                    sym = str(r["symbol"])
                    nm = str(r["name"] or "")
                    if not needle or needle in sym.lower() or needle in nm.lower():
                        results.append(sym)
                    if len(results) >= limit:
                        return results
    except sqlite3.Error:
        _log.debug("Không đọc được stock_market để autocomplete, dùng STOCK_CATALOG", exc_info=True)
    if not results:
        try:
            from economy.stock_ui import STOCK_CATALOG
            for sym, info in sorted(STOCK_CATALOG.items()):
                nm = str(info.get("name", "")) if isinstance(info, dict) else ""
                if not needle or needle in sym.lower() or needle in nm.lower():
                    results.append(sym)
                if len(results) >= limit:
                    break
        except ImportError:
            _log.debug("Không import được economy.stock_ui.STOCK_CATALOG", exc_info=True)
    return results


def autocomplete_job_companies(current: str = "", limit: int = 25) -> list[str]:
    """Gợi ý danh sách công ty việc làm từ economy.job_ui.CORPORATIONS."""
    from services.fts_search import _strip_vn_accents

    needle = _strip_vn_accents(current or "")
    results: list[str] = []
    try:
        from economy.job_ui import CORPORATIONS
        for code, info in sorted(CORPORATIONS.items()):
            cname = str(info.get("name") or code) if isinstance(info, dict) else str(code)
            if not needle or needle in _strip_vn_accents(code) or needle in _strip_vn_accents(cname):
                results.append(code)
            if len(results) >= limit:
                break
    except ImportError:
        _log.debug("Không import được economy.job_ui.CORPORATIONS", exc_info=True)
    return results


def _register_phase3_autocomplete_slash(cmd_mod: Any, tree: Any) -> None:
    app_commands = cmd_mod.app_commands
    discord = cmd_mod.discord

    async def _send_fts_paginated(interaction, heading: str, hits: list[dict[str, Any]]):
        lines = [f"• **{h['title']}** — {h['content']}" for h in hits]
        pages = cmd_mod._paginate_lines(lines)
        full_title = f"{heading} ({len(hits)} mục)"
        if len(pages) == 1:
            emb = discord.Embed(title=full_title, description=pages[0], color=0x5865F2)
            await interaction.followup.send(embed=emb)
        else:
            view = cmd_mod.KnowledgePaginationView(pages, full_title, interaction.user.id)
            await interaction.followup.send(embed=view.build_embed(), view=view)

    @tree.command(name="kyngo", description="Tra cứu Kỳ Ngộ nhanh theo tên bản đồ (FTS5, chạy song song lệnh s/S)")
    @app_commands.describe(ban_do="Tên bản đồ hoặc từ khóa (có dấu hoặc không dấu)")
    async def kyngo_cmd(interaction, ban_do: str):
        await interaction.response.defer(thinking=True)
        from services.fts_search import search_fts
        hits = search_fts(ban_do, source_types=("ky_ngo",), limit=100)
        if not hits:
            await interaction.followup.send(f"Chưa tìm thấy Kỳ Ngộ khớp với **{ban_do}**.")
            return
        await _send_fts_paginated(interaction, f"🧭 Kỳ Ngộ — {ban_do}", hits)

    @kyngo_cmd.autocomplete("ban_do")
    async def _kyngo_ac(interaction, current: str):
        return [app_commands.Choice(name=m, value=m) for m in autocomplete_ky_ngo_maps(current, limit=25)]

    @tree.command(name="nhangian", description="Tra cứu Nhân Gian nhanh theo tên bản đồ (FTS5, chạy song song lệnh s/S)")
    @app_commands.describe(ban_do="Tên bản đồ hoặc từ khóa (có dấu hoặc không dấu)")
    async def nhangian_cmd(interaction, ban_do: str):
        await interaction.response.defer(thinking=True)
        from services.fts_search import search_fts
        hits = search_fts(ban_do, source_types=("nhan_gian",), limit=100)
        if not hits:
            await interaction.followup.send(f"Chưa tìm thấy Nhân Gian khớp với **{ban_do}**.")
            return
        await _send_fts_paginated(interaction, f"📜 Nhân Gian — {ban_do}", hits)
    @nhangian_cmd.autocomplete("ban_do")
    async def _nhangian_ac(interaction, current: str):
        return [app_commands.Choice(name=m, value=m) for m in autocomplete_nhan_gian_maps(current, limit=25)]

    @tree.command(name="chungkhoan", description="Xem giá & biểu đồ tuần PNG của một mã cổ phiếu")
    @app_commands.describe(ma_cp="Mã cổ phiếu (vd: HYT, LINH...)")
    async def chungkhoan_cmd(interaction, ma_cp: str):
        await interaction.response.defer(thinking=True)
        import io
        from services.weekly_stock_chart import fetch_weekly_stock_series, render_weekly_stock_chart_png
        series = fetch_weekly_stock_series(ma_cp, days=7)
        png = render_weekly_stock_chart_png(ma_cp, days=7)
        msg = f"📈 **{series['symbol']}** ({series['name']}) — Giá hiện tại: **{series['current_price']:,.0f} Ngân phiếu**"
        await interaction.followup.send(msg, file=discord.File(io.BytesIO(png), filename=f"{series['symbol']}_weekly.png"))

    @chungkhoan_cmd.autocomplete("ma_cp")
    async def _ck_ac(interaction, current: str):
        return [app_commands.Choice(name=s, value=s) for s in autocomplete_stock_symbols(current, limit=25)]

    @tree.command(name="vieclam", description="Xem công ty việc làm (dùng song song với swork, scauca, sdaomo, ssanthu, schatcay, scd)")
    @app_commands.describe(cong_ty="Mã công ty muốn tra cứu")
    async def vieclam_cmd(interaction, cong_ty: str = ""):
        await interaction.response.defer(thinking=True)
        from economy.job_ui import CORPORATIONS
        code = str(cong_ty or "").strip().upper()
        info = CORPORATIONS.get(code)
        if info:
            cname = info.get("name", code)
            cmd_hint = info.get("job_cmd", "swork")
            await interaction.followup.send(f"🏢 **{cname}** (`{code}`) — Lệnh tiền tố nhanh: `{cmd_hint}` / `swork`")
        else:
            listing = ", ".join(f"`{k}`" for k in sorted(CORPORATIONS.keys())[:10])
            await interaction.followup.send(
                f"🏢 Các công ty hiện có: {listing}\n"
                "Lệnh tiền tố song song: `swork`, `scauca`, `sdaomo`, `ssanthu`, `schatcay`, `scd`."
            )

    @vieclam_cmd.autocomplete("cong_ty")
    async def _vl_ac(interaction, current: str):
        return [app_commands.Choice(name=c, value=c) for c in autocomplete_job_companies(current, limit=25)]
