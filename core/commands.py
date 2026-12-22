from services.db_core import log_admin_audit
import asyncio
import json
import os
import random
import re

try:
    import discord
    from discord import app_commands
except ImportError:
    discord = None
    app_commands = None

from core.ai_engine import generate_reply_sync
from services.channel_handlers import _parse_ingame_registration
from core.config import (
    EMOTION_MEDIA_FILE,
    GOSSIP_CHANNEL_NAME,
    MAX_KNOWLEDGE_ITEMS,
    REGISTER_CHANNEL_ID,
    get_characters_config,
    get_emotion_media_data,
    get_events_data,
    reload_all_static_configs,
)
from services.gdrive_sync import (
    sync_code_if_changed_sync,
    sync_data_files_to_drive_sync,
    sync_knowledge_to_drive_sync,
    upload_log_to_drive_sync,
)
from core.memory_engine import (
    count_knowledge,
    delete_knowledge_by_id,
    format_relevant_knowledge,
    get_member_profiles,
    get_recent_gossip_context,
    list_knowledge,
    search_historical_context,
    upsert_knowledge_item,
    upsert_member_ingame,
)
from services.utils import (
    format_member_roles_str,
    get_member_roles,
    has_admin_sync_permission,
)



_BaseDiscordView = discord.ui.View if (discord is not None and hasattr(discord, "ui")) else object


class KnowledgePaginationView(_BaseDiscordView):
    def __init__(self, pages: list[str], title: str, author_id: int, timeout: float = 180.0):
        if discord is not None and hasattr(discord, "ui"):
            super().__init__(timeout=timeout)
        self.pages = pages or ["Không có dữ liệu."]
        self.title = title
        self.author_id = int(author_id)
        self.page_idx = 0
        self._sync_buttons()

    def _sync_buttons(self):
        if hasattr(self, "prev_btn"):
            self.prev_btn.disabled = self.page_idx <= 0
        if hasattr(self, "next_btn"):
            self.next_btn.disabled = self.page_idx >= len(self.pages) - 1

    def build_embed(self):
        if discord is None:
            return None
        emb = discord.Embed(
            title=f"{self.title} (Trang {self.page_idx + 1}/{len(self.pages)})",
            description=self.pages[self.page_idx],
            color=0x5865F2,
        )
        return emb

    if discord is not None and hasattr(discord, "ui"):
        @discord.ui.button(label="◀ Trước", style=discord.ButtonStyle.secondary)
        async def prev_btn(self, interaction, button):
            if interaction.user.id != self.author_id:
                await interaction.response.send_message("Chỉ người gọi lệnh mới chuyển trang được nhé.", ephemeral=True)
                return
            if self.page_idx > 0:
                self.page_idx -= 1
            self._sync_buttons()
            await interaction.response.edit_message(embed=self.build_embed(), view=self)

        @discord.ui.button(label="Sau ▶", style=discord.ButtonStyle.secondary)
        async def next_btn(self, interaction, button):
            if interaction.user.id != self.author_id:
                await interaction.response.send_message("Chỉ người gọi lệnh mới chuyển trang được nhé.", ephemeral=True)
                return
            if self.page_idx < len(self.pages) - 1:
                self.page_idx += 1
            self._sync_buttons()
            await interaction.response.edit_message(embed=self.build_embed(), view=self)


def _paginate_lines(lines: list[str], max_chars: int = 1600, max_lines: int = 12) -> list[str]:
    if not lines:
        return []
    pages, cur, cur_len = [], [], 0
    for line in lines:
        add_len = len(line) + 1
        if cur and (len(cur) >= max_lines or cur_len + add_len > max_chars):
            pages.append("\n".join(cur))
            cur, cur_len = [line], len(line)
        else:
            cur.append(line)
            cur_len += add_len
    if cur:
        pages.append("\n".join(cur))
    return pages


def _save_emotion_media_settings_sync(updates: dict) -> dict:
    with open(EMOTION_MEDIA_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    settings = data.setdefault("settings", {})
    settings.update(updates)
    tmp_path = f"{EMOTION_MEDIA_FILE}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, EMOTION_MEDIA_FILE)
    reload_all_static_configs()
    return dict(settings)


def _format_mediastats_report() -> str:
    cfg = get_emotion_media_data()
    settings = cfg.get("settings") or {}
    emotions = cfg.get("emotions") or {}
    tot_r = tot_e = tot_s = tot_g = 0
    emo_lines = []
    for ek, ev in emotions.items():
        r_cnt = len(ev.get("reactions") or [])
        e_cnt = len(ev.get("inline_emojis") or [])
        s_cnt = len(ev.get("stickers") or [])
        g_cnt = len(ev.get("gifs") or [])
        tot_r += r_cnt
        tot_e += e_cnt
        tot_s += s_cnt
        tot_g += g_cnt
        emo_lines.append(f"• `{ek}`: react={r_cnt} | emoji={e_cnt} | sticker={s_cnt} | gif={g_cnt}")
    head = (
        "📊 **Thống kê kho Media & Tỉ lệ thả biểu cảm:**\n"
        f"• Tỉ lệ: reaction=`{settings.get('reaction_chance', 0.35)}` | "
        f"emoji=`{settings.get('inline_emoji_chance', 0.22)}` | "
        f"sticker=`{settings.get('sticker_chance', 0.12)}` | "
        f"gif=`{settings.get('gif_chance', 0.12)}` | "
        f"cooldown=`{settings.get('media_cooldown_sec', 45)}s`\n"
        f"• Tổng: **{len(emotions)}** nhóm | react={tot_r} | emoji={tot_e} | sticker={tot_s} | gif={tot_g}"
    )
    return head + "\n" + "\n".join(emo_lines)

def register_slash_commands(tree) -> None:
    if tree is None or app_commands is None or discord is None:
        return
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

    @tree.command(name="hoi_ai", description="Hỏi trực tiếp Jessica hoặc AYin về game, bang hội hoặc mẹo chơi")
    @app_commands.describe(cau_hoi="Nội dung bạn muốn hỏi", nhan_vat="Chọn Jessica hoặc AYin (mặc định ngẫu nhiên)")
    @app_commands.choices(nhan_vat=[
        app_commands.Choice(name="Jessica", value="char_1"),
        app_commands.Choice(name="AYin", value="char_2"),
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
            reply_txt = f"⚠️ Hiện chưa thể phản hồi ngay: {e}"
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
                "Minigame chat nhanh: `stungxu <ngua|sap> <xu>` • `staixiu <tai|xiu> <xu>`\n\n"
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

    @tree.command(name="diem_danh", description="Điểm danh nhận xu hằng ngày (có thưởng chuỗi liên tiếp)")
    async def slash_diem_danh(interaction):
        from community.community_features import claim_daily
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        ok, reward, new_bal, streak = await asyncio.to_thread(claim_daily, str(interaction.user.id), uname)
        if not ok:
            await interaction.response.send_message(f"⏰ Hôm nay bạn đã điểm danh rồi! Số dư hiện tại: **{new_bal:,} xu**.", ephemeral=True)
        else:
            await interaction.response.send_message(f"🎁 **{uname}** nhận **+{reward:,} xu** (chuỗi **{streak} ngày**) → Tổng: **{new_bal:,} xu**.")

    @tree.command(name="vi", description="Xem số dư xu, chuỗi điểm danh và cấp độ của bạn")
    async def slash_vi(interaction):
        from community.community_features import _resolve_tier_for_level, get_or_create_wallet, get_user_activity
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        w = await asyncio.to_thread(get_or_create_wallet, str(interaction.user.id), uname)
        act = await asyncio.to_thread(get_user_activity, str(interaction.user.id))
        tier = _resolve_tier_for_level(int(act.get("level", 0)))
        await interaction.response.send_message(
            f"💰 Ví của **{uname}**: **{int(w['balance']):,} xu** | Chuỗi điểm danh: **{int(w['streak'])} ngày**\n"
            f"{tier.get('emoji', '🌱')} Cấp độ: **Lv.{act['level']}** ({tier.get('title')})"
        )

    @tree.command(name="an_xin", description="Kêu gọi thành viên khác tặng xu (kèm nút tặng nhanh)")
    async def slash_an_xin(interaction):
        from community.community_features import BegDonateView
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        await interaction.response.send_message(
            f"🥣 <@{interaction.user.id}> đang chìa bát xin xu ngoài cổng Tiên Phủ!\n"
            f"Bấm nút bên dưới hoặc gõ `/tang_xu` (`stangxu <@{interaction.user.id}> <số_xu>`) để tiếp sức nhé!",
            view=BegDonateView(interaction.user.id, uname),
        )

    @tree.command(name="tang_xu", description="Tặng xu cho một thành viên khác")
    @app_commands.describe(nguoi_nhan="Thành viên nhận xu", so_xu="Số xu muốn tặng")
    async def slash_tang_xu(interaction, nguoi_nhan: discord.Member, so_xu: int):
        from community.community_features import transfer_coins
        from_name = getattr(interaction.user, "display_name", None) or interaction.user.name
        to_name = getattr(nguoi_nhan, "display_name", None) or nguoi_nhan.name
        _, msg = await asyncio.to_thread(transfer_coins, str(interaction.user.id), from_name, str(nguoi_nhan.id), to_name, int(so_xu))
        await interaction.response.send_message(msg)

    @tree.command(name="cau_ca", description="Câu cá kiếm xu (giãn cách 5 phút, nâng cần câu trong /cua_hang)")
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

    @tree.command(name="cua_hang", description="Xem cửa hàng công cụ và bảng giá thu mua cá/quặng")
    async def slash_cua_hang(interaction):
        from core.config import get_shop_items_config
        cfg = get_shop_items_config()
        lines = ["**Công cụ nâng cấp (`/mua <ma_vat_pham>`):**"]
        for t in cfg.get("tools") or []:
            lines.append(f"• {t['emoji']} **{t['name']}** (`{t['id']}`) — **{int(t['price']):,} xu** — {t['desc']}")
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

    @tree.command(name="ban", description="Bán cá hoặc quặng trong túi đồ lấy xu (nhập 'all' để bán hết)")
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

    @tree.command(name="mo_tk", description="Mở tài khoản ngân hàng (lãi gửi 2%/ngày, hạn mức vay 1.000 xu)")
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

    @tree.command(name="gui_tien", description="Gửi xu vào ngân hàng hưởng lãi suất +2%/ngày")
    @app_commands.describe(so_xu="Số xu cần gửi hoặc gõ 'all' để gửi hết")
    async def slash_gui_tien(interaction, so_xu: str):
        from community.community_features import bank_deposit
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        ok, reply = await asyncio.to_thread(bank_deposit, str(interaction.user.id), uname, so_xu)
        await interaction.response.send_message(reply, ephemeral=not ok)

    @tree.command(name="rut_tien", description="Rút xu từ ngân hàng về ví")
    @app_commands.describe(so_xu="Số xu cần rút hoặc gõ 'all' để rút hết")
    async def slash_rut_tien(interaction, so_xu: str):
        from community.community_features import bank_withdraw
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        ok, reply = await asyncio.to_thread(bank_withdraw, str(interaction.user.id), uname, so_xu)
        await interaction.response.send_message(reply, ephemeral=not ok)

    @tree.command(name="vay_tien", description="Vay xu từ ngân hàng (tối đa 1.000 xu, lãi vay 5%/ngày)")
    @app_commands.describe(so_xu="Số xu cần vay")
    async def slash_vay_tien(interaction, so_xu: int):
        from community.community_features import bank_borrow
        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
        ok, reply = await asyncio.to_thread(bank_borrow, str(interaction.user.id), uname, so_xu)
        await interaction.response.send_message(reply, ephemeral=not ok)

    @tree.command(name="tra_no", description="Trả nợ vay ngân hàng")
    @app_commands.describe(so_xu="Số xu trả nợ hoặc gõ 'all' để trả tối đa")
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
            await interaction.response.send_message("📊 Chưa có dữ liệu ví xu nào.", ephemeral=True)
            return
        lines = [f"**{idx}.** **{r['display_name']}** — **{int(r['balance']):,} xu**" for idx, r in enumerate(rows, 1)]
        await interaction.response.send_message(embed=discord.Embed(title="🏆 Phú Hộ Giải Trí Đường", description="\n".join(lines), color=0xF59E0B))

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

async def handle_admin_commands(message, content: str, low_cmd: str) -> bool:

    low_cmd = content.lower()
    if (
        low_cmd in ("ssynclog", "ssynccode", "ssyncknowledge", "ssyncevents", "smediastats", "sgossip", "shealth", "susage", "ssetuptable", "sbxhchat", "stopchat", "schannels")
        or low_cmd in ("scongxu", "struxu", "sadminxu")
        or low_cmd.startswith(("sghim ", "ssetrate ", "sforget ", "scongxu ", "struxu ", "sadminxu "))
    ):
        if not has_admin_sync_permission(message.author):
            await message.channel.send("⚠️ Lệnh quản trị chỉ dành cho ban quản trị / lãnh đạo bang.")
            return True
        if low_cmd == "shealth":
            from core.config import ALL_GEMINI_KEYS, DB_PATH
            from core.ai_engine import get_api_key_health
            from services.db_core import get_pragma_status
            db_bytes = os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0
            k_cnt = await asyncio.to_thread(count_knowledge)
            prag = await asyncio.to_thread(get_pragma_status)
            kh = get_api_key_health(len(ALL_GEMINI_KEYS))
            await message.channel.send(
                f"🩺 **Sức khỏe hệ thống Linh Lung Bot**\n"
                f"• API Keys: **{kh['healthy']}/{kh['total']}** khỏe | **{kh['cooling']}** đang cooldown\n"
                f"• SQLite: **{db_bytes/1024:.1f} KB** | `journal={prag.get('journal_mode', '?')}` | `user_version={prag.get('user_version', '?')}`\n"
                f"• Tri thức: **{k_cnt}** mục"
            )
        elif low_cmd == "susage":
            from services.db_core import get_api_usage_summary
            rows = await asyncio.to_thread(get_api_usage_summary, 7)
            if not rows:
                await message.channel.send("📊 Chưa có dữ liệu thống kê lượt gọi AI.")
            else:
                lines = ["📊 **Thống kê lượt gọi Gemini AI (7 ngày gần nhất):**"]
                for r in rows:
                    lines.append(
                        f"• `{r['date_str']}`: **{r['calls']}** lượt "
                        f"(OK: **{r['ok_calls']}** | 429: **{r['err_429']}** | 401/403: **{r['err_auth']}**)"
                    )
                await message.channel.send("\n".join(lines))
        elif low_cmd == "ssynclog":
            await message.channel.send(f"🧾 {await asyncio.to_thread(upload_log_to_drive_sync)}")
        elif low_cmd == "ssynccode":
            await asyncio.to_thread(log_admin_audit, message.author.id, getattr(message.author, "display_name", message.author.name), message.channel.id, "SYNCCODE", content[:180])
            _, msg = await asyncio.to_thread(sync_code_if_changed_sync, True)
            await message.channel.send(f"💻 {msg}")
        elif low_cmd == "ssyncknowledge":
            await asyncio.to_thread(log_admin_audit, message.author.id, getattr(message.author, "display_name", message.author.name), message.channel.id, "SYNCKNOWLEDGE", content[:180])
            try:
                msg = await asyncio.wait_for(asyncio.to_thread(sync_knowledge_to_drive_sync), timeout=20)
                k_cnt = await asyncio.to_thread(count_knowledge)
                await message.channel.send(f"🧠 {msg} (Hiện có {k_cnt} mục tri thức)")
            except asyncio.TimeoutError:
                await message.channel.send("⚠️ Đồng bộ tri thức quá thời gian chờ (20s), vui lòng thử lại.")
            except Exception as e:
                await message.channel.send(f"⚠️ Lỗi đồng bộ tri thức: {e}")
        elif low_cmd == "ssyncevents":
            await asyncio.to_thread(log_admin_audit, message.author.id, getattr(message.author, "display_name", message.author.name), message.channel.id, "SYNCEVENTS", content[:180])
            reloaded = await asyncio.to_thread(reload_all_static_configs)
            msg = await asyncio.to_thread(sync_data_files_to_drive_sync)
            await message.channel.send(
                f"📅 Đã nạp lại cấu hình (events={reloaded['events']}, holidays={reloaded['holidays']}, roles={reloaded['roles']}) | {msg}"
            )
        elif low_cmd.startswith("sghim "):
            await asyncio.to_thread(log_admin_audit, message.author.id, getattr(message.author, "display_name", message.author.name), message.channel.id, "GHIM", content[:180])
            pin_text = content[len("sghim "):].strip()
            sender_name = getattr(message.author, "display_name", None) or message.author.name
            ok = await asyncio.to_thread(upsert_knowledge_item, "quy_uoc_bang", "Ghim bang hội", pin_text, sender_name, 1, 10)
            if ok:
                await asyncio.to_thread(sync_knowledge_to_drive_sync)
                await message.channel.send(f"📌 Đã ghim tri thức: `{pin_text[:120]}`")
            else:
                await message.channel.send("⚠️ Nội dung ghim quá ngắn hoặc không hợp lệ.")
        elif low_cmd == "ssetuptable":
            await asyncio.to_thread(log_admin_audit, message.author.id, getattr(message.author, "display_name", message.author.name), message.channel.id, "SETUPTABLE", content[:180])
            from core.config import SECT_CHANNEL_ID
            from community.community_features import send_sect_button_panel
            target_ch = message.guild.get_channel(SECT_CHANNEL_ID) if (message.guild and SECT_CHANNEL_ID) else message.channel
            if target_ch is None:
                await message.channel.send("⚠️ Không tìm thấy kênh Lưu phái đường.")
            else:
                await send_sect_button_panel(target_ch)
                await message.channel.send(f"✅ Đã đăng bảng **8 Lưu Phái** tại <#{target_ch.id}>!")
        elif low_cmd in ("sbxhchat", "stopchat"):
            from community.community_features import get_activity_leaderboard
            rows = await asyncio.to_thread(get_activity_leaderboard, 10)
            if not rows:
                await message.channel.send("📊 Chưa có dữ liệu độ sôi nổi Chat chung.")
            else:
                lines = ["🏅 **Bảng xếp hạng độ sôi nổi Chat chung (Đài Vinh Danh):**"]
                for idx, r in enumerate(rows, 1):
                    lines.append(f"{idx}. **{r['display_name']}** — **{int(r['msg_count'])} tin** (Cấp {int(r['current_tier'])})")
                await message.channel.send("\n".join(lines))
        elif low_cmd == "schannels":
            from core.config import get_channels_config
            ch_map = get_channels_config().get("channels") or {}
            lines = ["📡 **Bản đồ cấu hình đa kênh Linh Lung AI Bot v2:**"]
            for cid, info in ch_map.items():
                lines.append(f"• **{info.get('name', cid)}** (`{cid}`) — mode: `{info.get('mode')}` ({info.get('category', '')})")
            await message.channel.send("\n".join(lines)[:1900])
        elif low_cmd in ("scongxu", "struxu", "sadminxu") or low_cmd.startswith(("scongxu ", "struxu ", "sadminxu ")):
            from community.community_features import COIN_ICON, _parse_bet_token, admin_adjust_coins, record_tx
            parts = content.split()
            cmd_head = parts[0].lower() if parts else ""
            if cmd_head == "scongxu":
                sign = 1
                arg_slice = parts[1:]
            elif cmd_head == "struxu":
                sign = -1
                arg_slice = parts[1:]
            else:
                if len(parts) < 2 or parts[1] not in ("+", "-", "cong", "tru", "add", "sub"):
                    await message.channel.send("⚠️ Cú pháp: `scongxu @tên <xu> [lý do]` • `struxu @tên <xu> [lý do]` • `sadminxu <+|-> @tên <xu> [lý do]`")
                    return True
                sign = 1 if parts[1] in ("+", "cong", "add") else -1
                arg_slice = parts[2:]

            mentions = getattr(message, "mentions", None) or []
            if not mentions:
                await message.channel.send("⚠️ Vui lòng `@tag` thành viên cần cộng/trừ xu.")
                return True
            amt_idx = next((i for i, tok in enumerate(arg_slice) if _parse_bet_token(tok) is not None and not tok.startswith("<@")), None)
            if amt_idx is None:
                await message.channel.send("⚠️ Vui lòng nhập số xu hợp lệ (hỗ trợ `10k`, `1m`).")
                return True
            amt = _parse_bet_token(arg_slice[amt_idx])
            if amt is None or amt <= 0 or amt > 100_000_000:
                await message.channel.send("⚠️ Số xu điều chỉnh phải từ **1** đến **100.000.000 xu**.")
                return True

            target = mentions[0]
            if getattr(target, "bot", False):
                await message.channel.send("⚠️ Không thể cộng hoặc trừ xu cho tài khoản bot.")
                return True
            t_id = str(target.id)
            t_name = getattr(target, "display_name", None) or target.name
            actor_name = getattr(message.author, "display_name", None) or message.author.name
            reason = " ".join(arg_slice[amt_idx + 1:]).strip()[:100] or ("Admin cộng xu" if sign > 0 else "Admin trừ xu")
            delta = amt if sign > 0 else -amt

            before_bal, actual_delta, after_bal = await asyncio.to_thread(admin_adjust_coins, t_id, t_name, delta)
            tx_kind = "admin_add" if sign > 0 else "admin_sub"
            await asyncio.to_thread(record_tx, t_id, tx_kind, actual_delta, after_bal, f"{reason} (bởi {actor_name})")
            await asyncio.to_thread(
                log_admin_audit,
                message.author.id,
                actor_name,
                message.channel.id,
                "ADMIN_ADD_XU" if sign > 0 else "ADMIN_SUB_XU",
                f"target={t_id} ({t_name}) delta={actual_delta} bal={after_bal} reason={reason}",
            )
            action_lbl = "cộng" if sign > 0 else "trừ"
            sign_str = f"+{actual_delta:,}" if actual_delta >= 0 else f"{actual_delta:,}"
            await message.channel.send(
                f"🛡️ **Quản trị viên {actor_name}** đã **{action_lbl}** xu cho **{t_name}** ({sign_str} xu {COIN_ICON})\n"
                f"• Số dư: **{before_bal:,}** → **{after_bal:,} xu {COIN_ICON}** | Lý do: *{reason}*"
            )
        elif low_cmd == "smediastats":
            report = await asyncio.to_thread(_format_mediastats_report)
            await message.channel.send(report[:1980])
        elif low_cmd.startswith("ssetrate "):
            await asyncio.to_thread(log_admin_audit, message.author.id, getattr(message.author, "display_name", message.author.name), message.channel.id, "SETRATE", content[:180])
            parts = content.split()
            if len(parts) != 3:
                await message.channel.send("⚠️ Cú pháp: `ssetrate <reaction|emoji|sticker|gif|cooldown> <giá trị>`")
                return True
            key_map = {
                "reaction": "reaction_chance",
                "emoji": "inline_emoji_chance",
                "sticker": "sticker_chance",
                "gif": "gif_chance",
                "cooldown": "media_cooldown_sec",
            }
            target_key = key_map.get(parts[1].lower())
            if not target_key:
                await message.channel.send("⚠️ Tham số hợp lệ: `reaction`, `emoji`, `sticker`, `gif`, `cooldown`.")
                return True
            try:
                raw_val = float(parts[2].replace("%", ""))
            except ValueError:
                await message.channel.send("⚠️ Giá trị phải là số (ví dụ `0.25` hoặc `25%`, cooldown tính bằng giây).")
                return True
            if target_key == "media_cooldown_sec":
                if raw_val < 0 or raw_val > 3600:
                    await message.channel.send("⚠️ Cooldown phải nằm trong khoảng `0` đến `3600` giây.")
                    return True
                new_val = int(round(raw_val))
            else:
                if raw_val > 1.0 and raw_val <= 100.0:
                    raw_val = raw_val / 100.0
                if raw_val < 0.0 or raw_val > 1.0:
                    await message.channel.send("⚠️ Tỉ lệ phải nằm trong khoảng `0.0` đến `1.0` (hoặc `0%`–`100%`).")
                    return True
                new_val = round(raw_val, 4)
            await asyncio.to_thread(_save_emotion_media_settings_sync, {target_key: new_val})
            await message.channel.send(f"⚙️ Đã cập nhật `{target_key}` = `{new_val}`.")
        elif low_cmd == "sgossip":
            g_txt = await asyncio.to_thread(get_recent_gossip_context, 8, 21600.0)
            if not g_txt:
                await message.channel.send("🍵 Hiện chưa có mẩu chuyện hóng nào trong 6 giờ qua.")
            else:
                await message.channel.send(f"🍵 **Chuyện hóng gần đây ({GOSSIP_CHANNEL_NAME}):**\n{g_txt[:1850]}")
        elif low_cmd.startswith("sforget "):
            await asyncio.to_thread(log_admin_audit, message.author.id, getattr(message.author, "display_name", message.author.name), message.channel.id, "FORGET", content[:180])
            id_str = content[len("sforget "):].strip().lstrip("#")
            if not id_str.isdigit():
                await message.channel.send("⚠️ Cú pháp: `sforget <id_tri_thức>` (xem ID bằng `skienthuc` hoặc `/tim_thu`).")
                return True
            ok = await asyncio.to_thread(delete_knowledge_by_id, int(id_str))
            if ok:
                await asyncio.to_thread(sync_knowledge_to_drive_sync)
                await message.channel.send(f"🗑️ Đã xóa mục tri thức `#{id_str}` khỏi bộ nhớ.")
            else:
                await message.channel.send(f"⚠️ Không tìm thấy mục tri thức `#{id_str}`.")
        return True

    return False

async def handle_lookup_commands(message, content: str, low_cmd: str, bot, ref_user) -> bool:
    if low_cmd == "svaitro" or low_cmd.startswith("svaitro "):
        target = ref_user or message.author
        tname = getattr(target, "display_name", None) or target.name
        troles = format_member_roles_str(get_member_roles(target, max_roles=12))
        await message.channel.send(f"🪪 **{tname}** (`{target.id}`) — Chức vụ/Môn phái: **{troles}**")
        return True

    if low_cmd == "shoso" or low_cmd.startswith("shoso "):
        q = content[len("shoso"):].strip()
        profs = await asyncio.to_thread(get_member_profiles, q, 6)
        if not profs:
            await message.channel.send("📇 Chưa có hồ sơ thành viên nào khớp trong dữ liệu.")
            return True
        lines = [
            f"• **{p['display_name']}**{(' (Ingame: **' + p['ingame_name'] + '**)') if p.get('ingame_name') else ''} — Phái: {p['sect'] or 'Chưa rõ'} | Role: {p['roles'] or 'Thành viên'}"
            for p in profs
        ]
        await message.channel.send("📇 **Hồ sơ thành viên Linh Lung:**\n" + "\n".join(lines))
        return True

    if low_cmd == "skienthuc" or low_cmd.startswith("skienthuc "):
        kw = content[len("skienthuc"):].strip()
        k_cnt = await asyncio.to_thread(count_knowledge)
        if k_cnt == 0:
            await message.channel.send("🧠 Kho tri thức hiện chưa có mục nào được lưu.")
            return True
        stopwords = get_characters_config()["VN_STOPWORDS"]
        if kw:
            body = await asyncio.to_thread(format_relevant_knowledge, kw, stopwords, 5)
            body = body or f"Không tìm thấy mục tri thức khớp với `{kw}`."
            await message.channel.send(f"🧠 **Tri thức khớp `{kw}`:**\n{body}")
        else:
            top_items = await asyncio.to_thread(list_knowledge, 5)
            recent_f = "\n".join(f"- {'📌 ' if x.get('pinned') else ''}{x.get('fact', '')}" for x in top_items)
            await message.channel.send(f"🧠 **5 tri thức nổi bật ({k_cnt}/{MAX_KNOWLEDGE_ITEMS}):**\n{recent_f}")
        return True

    if low_cmd == "ssyncbaodanh":
        if not has_admin_sync_permission(message.author):
            await message.channel.send("⚠️ Lệnh quản trị chỉ dành cho ban quản trị / lãnh đạo bang.")
            return True
        reg_ch = bot.get_channel(REGISTER_CHANNEL_ID) if REGISTER_CHANNEL_ID else None
        if reg_ch is None:
            await message.channel.send("⚠️ Chưa cấu hình `REGISTER_CHANNEL_ID` hoặc bot chưa thấy kênh báo danh.")
            return True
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
        await message.channel.send(f"📝 Đã đồng bộ xong **{cnt}** tên ingame từ kênh báo danh.")
        return True

    return False
