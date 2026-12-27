from services.db_core import log_admin_audit
from shared.errors import DB_IO_ERRORS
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
    """Đăng ký toàn bộ lệnh slash (đã tách theo nhóm ở core/commands_slash_service.py)."""
    import sys
    from core.commands_slash_service import register_all_slash_commands
    register_all_slash_commands(sys.modules[__name__], tree)

ADMIN_GROUP_CMDS = frozenset({
    "ssynclog", "ssynccode", "ssyncknowledge", "ssyncevents", "smediastats", "sgossip",
    "shealth", "susage", "ssetuptable", "sbxhchat", "stopchat", "schannels",
    "scongxu", "struxu", "sadminxu", "ssetupadmin",
})
ADMIN_GROUP_PREFIXES = (
    "sghim ", "ssetrate ", "sforget ", "scongxu ", "struxu ", "sadminxu ",
    "sadmintien ", "sadminquall ",
)
ADMIN_GROUP_EXACT_CURRENCY = frozenset({"sadmintien", "sadminquall"})


async def handle_admin_commands(message, content: str, low_cmd: str, bot=None) -> bool:

    low_cmd = content.lower()
    is_admin_group = (
        low_cmd in ADMIN_GROUP_CMDS
        or low_cmd.startswith(ADMIN_GROUP_PREFIXES)
        or (low_cmd.split() or [""])[0] in ADMIN_GROUP_EXACT_CURRENCY
    )
    if not is_admin_group:
        return False
    if not has_admin_sync_permission(message.author):
        await message.channel.send("⚠️ Lệnh quản trị chỉ dành cho ban quản trị / lãnh đạo bang.")
        return True
    for handler in (_admin_status_commands, _admin_sync_commands, _admin_content_commands,
                    _admin_currency_commands, _admin_coin_commands):
        if await handler(message, content, low_cmd):
            return True
    if await _admin_panel_commands(message, content, low_cmd, bot):
        return True
    return True


async def _admin_status_commands(message, content: str, low_cmd: str) -> bool:
    """Sức khỏe hệ thống, thống kê gọi AI, bản đồ kênh."""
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
        return True

    if low_cmd == "susage":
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
        return True

    if low_cmd == "schannels":
        from core.config import get_channels_config
        ch_map = get_channels_config().get("channels") or {}
        lines = ["📡 **Bản đồ cấu hình đa kênh Linh Lung AI Bot v2:**"]
        for cid, info in ch_map.items():
            lines.append(f"• **{info.get('name', cid)}** (`{cid}`) — mode: `{info.get('mode')}` ({info.get('category', '')})")
        await message.channel.send("\n".join(lines)[:1900])
        return True

    return False


async def _admin_sync_commands(message, content: str, low_cmd: str) -> bool:
    """Đồng bộ log / code / tri thức / dữ liệu tĩnh lên Google Drive."""
    actor_name = getattr(message.author, "display_name", message.author.name)

    if low_cmd == "ssynclog":
        await message.channel.send(f"🧾 {await asyncio.to_thread(upload_log_to_drive_sync)}")
        return True

    if low_cmd == "ssynccode":
        await asyncio.to_thread(log_admin_audit, message.author.id, actor_name, message.channel.id, "SYNCCODE", content[:180])
        # Chỉ đẩy các file code có hash thay đổi (force=False); tránh upload lại 60+ file mỗi lần.
        _, msg = await asyncio.to_thread(sync_code_if_changed_sync, False)
        await message.channel.send(f"💻 {msg}")
        return True

    if low_cmd == "ssyncknowledge":
        await asyncio.to_thread(log_admin_audit, message.author.id, actor_name, message.channel.id, "SYNCKNOWLEDGE", content[:180])
        try:
            msg = await asyncio.wait_for(asyncio.to_thread(sync_knowledge_to_drive_sync), timeout=60)
            k_cnt = await asyncio.to_thread(count_knowledge)
            await message.channel.send(f"🧠 {msg} (Hiện có {k_cnt} mục tri thức)")
        except asyncio.TimeoutError:
            await message.channel.send("⚠️ Đồng bộ tri thức quá thời gian chờ (60s), vui lòng thử lại.")
        except DB_IO_ERRORS as e:
            await message.channel.send(f"⚠️ Lỗi đồng bộ tri thức: {e}")
        return True

    if low_cmd == "ssyncevents":
        await asyncio.to_thread(log_admin_audit, message.author.id, actor_name, message.channel.id, "SYNCEVENTS", content[:180])
        reloaded = await asyncio.to_thread(reload_all_static_configs)
        msg = await asyncio.to_thread(sync_data_files_to_drive_sync)
        await message.channel.send(
            f"📅 Đã nạp lại cấu hình (events={reloaded['events']}, holidays={reloaded['holidays']}, roles={reloaded['roles']}) | {msg}"
        )
        return True

    return False


async def _admin_content_commands(message, content: str, low_cmd: str) -> bool:
    """Ghim tri thức, bảng Lưu phái, BXH chat, mediastats, ssetrate, sgossip, sforget."""
    actor_name = getattr(message.author, "display_name", None) or message.author.name

    if low_cmd.startswith("sghim "):
        await asyncio.to_thread(log_admin_audit, message.author.id, actor_name, message.channel.id, "GHIM", content[:180])
        pin_text = content[len("sghim "):].strip()
        ok = await asyncio.to_thread(upsert_knowledge_item, "quy_uoc_bang", "Ghim bang hội", pin_text, actor_name, 1, 10)
        if ok:
            await asyncio.to_thread(sync_knowledge_to_drive_sync)
            await message.channel.send(f"📌 Đã ghim tri thức: `{pin_text[:120]}`")
        else:
            await message.channel.send("⚠️ Nội dung ghim quá ngắn hoặc không hợp lệ.")
        return True

    if low_cmd == "ssetuptable":
        await asyncio.to_thread(log_admin_audit, message.author.id, actor_name, message.channel.id, "SETUPTABLE", content[:180])
        from core.config import SECT_CHANNEL_ID
        from community.community_features import send_sect_button_panel
        target_ch = message.guild.get_channel(SECT_CHANNEL_ID) if (message.guild and SECT_CHANNEL_ID) else message.channel
        if target_ch is None:
            await message.channel.send("⚠️ Không tìm thấy kênh Lưu phái đường.")
        else:
            await send_sect_button_panel(target_ch)
            await message.channel.send(f"✅ Đã đăng bảng **8 Lưu Phái** tại <#{target_ch.id}>!")
        return True

    if low_cmd in ("sbxhchat", "stopchat"):
        from community.community_features import get_activity_leaderboard
        rows = await asyncio.to_thread(get_activity_leaderboard, 10)
        if not rows:
            await message.channel.send("📊 Chưa có dữ liệu độ sôi nổi Chat chung.")
        else:
            lines = ["🏅 **Bảng xếp hạng độ sôi nổi Chat chung (Đài Vinh Danh):**"]
            for idx, r in enumerate(rows, 1):
                lines.append(f"{idx}. **{r['display_name']}** — **{int(r['msg_count'])} tin** (Cấp {int(r['current_tier'])})")
            await message.channel.send("\n".join(lines))
        return True

    if low_cmd == "smediastats":
        report = await asyncio.to_thread(_format_mediastats_report)
        await message.channel.send(report[:1980])
        return True

    if low_cmd.startswith("ssetrate "):
        await asyncio.to_thread(log_admin_audit, message.author.id, actor_name, message.channel.id, "SETRATE", content[:180])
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
        return True

    if low_cmd == "sgossip":
        g_txt = await asyncio.to_thread(get_recent_gossip_context, 8, 21600.0)
        if not g_txt:
            await message.channel.send("🍵 Hiện chưa có mẩu chuyện hóng nào trong 6 giờ qua.")
        else:
            await message.channel.send(f"🍵 **Chuyện hóng gần đây ({GOSSIP_CHANNEL_NAME}):**\n{g_txt[:1850]}")
        return True

    if low_cmd.startswith("sforget "):
        await asyncio.to_thread(log_admin_audit, message.author.id, actor_name, message.channel.id, "FORGET", content[:180])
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


def _message_bot_client(message):
    """Lấy client Discord từ message (fallback khi handler không nhận tham số bot)."""
    state = getattr(message, "_state", None)
    getter = getattr(state, "_get_client", None)
    if getter is not None:
        try:
            return getter()
        except (AttributeError, RuntimeError, TypeError):
            return None
    return getattr(message, "client", None)


def _admin_currency_syntax() -> str:
    return (
        "⚠️ Cú pháp:\n"
        "• `sadmintien <+|-> @tên <số> <np|xu|vnk|vnm|vnn> [lý do]`\n"
        "• `sadminquall <số> <np|xu|vnk|vnm|vnn> [lý do]`\n"
        "Loại tiền: `np` Ngân phiếu · `xu` Xu · `vnk` Văn ngọc khóa · `vnm` Văn ngọc mây · `vnn` Văn ngọc nạp"
    )


async def _admin_currency_commands(message, content: str, low_cmd: str) -> bool:
    """sadmintien / sadminquall — cộng/trừ & tặng quà all cho cả 5 loại tiền tệ."""
    if not low_cmd.startswith(("sadmintien", "sadminquall")):
        return False
    parts = content.split()
    cmd_head = parts[0].lower() if parts else ""
    if cmd_head not in ADMIN_GROUP_EXACT_CURRENCY:
        return False
    from core.admin_ops import MAX_ADJUST_AMOUNT, MAX_GIFT_AMOUNT, adjust_currency, gift_all
    from economy.economy_plus import normalize_currency, parse_amount_token

    mention_re = re.compile(r"<@!?(\d+)>")
    is_gift = cmd_head == "sadminquall"
    rest = parts[1:]
    sign = 1
    if not is_gift:
        if not rest or rest[0].lower() not in ("+", "-", "cong", "tru", "add", "sub"):
            await message.channel.send(_admin_currency_syntax())
            return True
        sign = 1 if rest[0].lower() in ("+", "cong", "add") else -1
        rest = rest[1:]

    mentions = getattr(message, "mentions", None) or []
    target = None if is_gift else (mentions[0] if mentions else None)
    raw_target_id = ""
    if not is_gift and target is None:
        for tok in rest:
            if re.fullmatch(r"\d{15,25}", tok):
                raw_target_id = tok
                break
        if not raw_target_id:
            await message.channel.send("⚠️ Vui lòng `@tag` người nhận (hoặc nhập `user_id`).")
            return True

    skip_tokens = {raw_target_id} if raw_target_id else set()
    amt_idx = None
    for i, tok in enumerate(rest):
        if mention_re.search(tok) or tok in skip_tokens:
            continue
        if parse_amount_token(tok) is not None:
            amt_idx = i
            break
    if amt_idx is None:
        await message.channel.send(_admin_currency_syntax())
        return True
    amount = parse_amount_token(rest[amt_idx])
    cur_key = None
    cur_idx = None
    for i in range(amt_idx + 1, len(rest)):
        if mention_re.search(rest[i]):
            continue
        if normalize_currency(rest[i]):
            cur_key, cur_idx = normalize_currency(rest[i]), i
            break
    if cur_key is None:
        await message.channel.send(_admin_currency_syntax())
        return True
    reason = " ".join(rest[cur_idx + 1:]).strip()[:120]

    if amount is None or amount <= 0:
        await message.channel.send("⚠️ Số lượng phải là số dương (hỗ trợ `10k`, `1m`).")
        return True

    try:
        if is_gift:
            if amount > MAX_GIFT_AMOUNT:
                await message.channel.send(f"⚠️ Số lượng phát tối đa **{MAX_GIFT_AMOUNT:,}** mỗi ví.")
                return True
            ok, text = await gift_all(
                message.author, cur_key, int(amount), reason,
                channel_id=getattr(getattr(message, "channel", None), "id", 0) or 0,
            )
            await message.channel.send(text)
            return True

        if amount > MAX_ADJUST_AMOUNT:
            await message.channel.send(f"⚠️ Số lượng điều chỉnh tối đa **{MAX_ADJUST_AMOUNT:,}** mỗi lần.")
            return True
        if target is not None:
            t_id = str(getattr(target, "id", "") or "")
            t_name = getattr(target, "display_name", None) or getattr(target, "name", None) or t_id
            if getattr(target, "bot", False):
                await message.channel.send("⚠️ Không thể cộng hoặc trừ tiền cho tài khoản bot.")
                return True
        else:
            t_id = raw_target_id
            t_name = t_id
        ok, text = await adjust_currency(
            message.author, t_id, t_name, cur_key, sign * int(amount), reason,
            channel_id=getattr(getattr(message, "channel", None), "id", 0) or 0,
        )
        await message.channel.send(text)
    except (OSError, RuntimeError, ValueError, KeyError) as err:
        await message.channel.send(f"⚠️ Lỗi khi xử lý quản trị tiền tệ: {err}")
    return True


async def _admin_panel_commands(message, content: str, low_cmd: str, bot=None) -> bool:
    """ssetupadmin — đăng hoặc làm mới Bảng Điều Khiển Admin tại kênh #cmd."""
    if (low_cmd.split() or [""])[0] != "ssetupadmin":
        return False
    from core.admin_panel import panel_status_text, publish_admin_panel, register_admin_panel_view

    client = bot or _message_bot_client(message)
    if client is None:
        await message.channel.send("⚠️ Không xác định được bot để đăng bảng điều khiển.")
        return True
    register_admin_panel_view(client)
    result = await publish_admin_panel(client, rebuild=False)
    await message.channel.send(panel_status_text(result))
    return True


async def _admin_coin_commands(message, content: str, low_cmd: str) -> bool:
    """Cộng/trừ Ngân phiếu thủ công: scongxu / struxu / sadminxu."""
    if not low_cmd.startswith(("scongxu", "struxu", "sadminxu")):
        return False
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
            await message.channel.send("⚠️ Cú pháp: `scongxu @tên <số> [lý do]` • `struxu @tên <số> [lý do]` • `sadminxu <+|-> @tên <số> [lý do]`")
            return True
        sign = 1 if parts[1] in ("+", "cong", "add") else -1
        arg_slice = parts[2:]

    mentions = getattr(message, "mentions", None) or []
    if not mentions:
        await message.channel.send("⚠️ Vui lòng `@tag` thành viên cần cộng/trừ Ngân phiếu.")
        return True
    amt_idx = next((i for i, tok in enumerate(arg_slice) if _parse_bet_token(tok) is not None and not tok.startswith("<@")), None)
    if amt_idx is None:
        await message.channel.send("⚠️ Vui lòng nhập số Ngân phiếu hợp lệ (hỗ trợ `10k`, `1m`).")
        return True
    amt = _parse_bet_token(arg_slice[amt_idx])
    if amt is None or amt <= 0 or amt > 100_000_000:
        await message.channel.send("⚠️ Số Ngân phiếu điều chỉnh phải từ **1** đến **100.000.000 Ngân phiếu**.")
        return True

    target = mentions[0]
    if getattr(target, "bot", False):
        await message.channel.send("⚠️ Không thể cộng hoặc trừ Ngân phiếu cho tài khoản bot.")
        return True
    t_id = str(target.id)
    t_name = getattr(target, "display_name", None) or target.name
    actor_name = getattr(message.author, "display_name", None) or message.author.name
    reason = " ".join(arg_slice[amt_idx + 1:]).strip()[:100] or ("Admin cộng Ngân phiếu" if sign > 0 else "Admin trừ Ngân phiếu")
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
        f"🛡️ **Quản trị viên {actor_name}** đã **{action_lbl}** Ngân phiếu cho **{t_name}** ({sign_str} Ngân phiếu {COIN_ICON})\n"
        f"• Số dư: **{before_bal:,}** → **{after_bal:,} Ngân phiếu {COIN_ICON}** | Lý do: *{reason}*"
    )
    return True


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
