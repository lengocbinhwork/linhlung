import sqlite3
from core.logger_setup import get_logger
_log = get_logger("bot")

import asyncio

_BG_BOT_TASKS: set[asyncio.Task] = set()

def _spawn_bot_task(coro, loop=None):
    t = loop.create_task(coro) if loop is not None else asyncio.create_task(coro)
    _BG_BOT_TASKS.add(t)
    t.add_done_callback(_BG_BOT_TASKS.discard)
    return t
import hashlib
import json
import os
import random
import re
import time

try:
    import discord
    from discord import app_commands
except ImportError:
    discord = None
    app_commands = None

from services.discord_sender import send_bot_log
from community.community_features import (
    SectButtonPanelView,
    handle_economy_command,
    process_hall_of_fame_activity,
)
from core.ai_engine import (
    auto_discover_knowledge_if_missing,
    generate_reply_sync,
    get_bot_client,
    get_last_ai_spoke_ts,
    learn_from_message_bg,
    register_bot_client,
    send_webhook,
    should_attempt_learning,
    speak_as,
    state_lock,
)
from core.config import (
    ADMIN_CMD_CHANNEL_ID,
    AI_TEAM_CHANNEL_ID,
    HALL_OF_FAME_CHANNEL_ID,
    ANNOUNCEMENT_CHANNEL_ID,
    BOT_LOG_CHANNEL_ID,
    LIBRARY_CHANNEL_ID,
    RULES_CHANNEL_ID,
    SECT_CHANNEL_ID,
    WELCOME_CHANNEL_ID,
    CUSTOM_MEDIA_DIR,
    EMOTION_MEDIA_FILE,
    FOLLOWUP_WINDOW_SEC,
    GOSSIP_CHANNEL_ID,
    GOSSIP_CHANNEL_NAME,
    MAX_IMAGE_BYTES,
    MAX_KNOWLEDGE_ITEMS,
    MEDIA_CONTRIB_CHANNEL_ID,
    RANDOM_CHAT_CHANCE,
    RANDOM_CHAT_COOLDOWN_SEC,
    REGISTER_CHANNEL_ID,
    UNMENTIONED_REPLY_CHANCE,
    WATCH_CHANNEL_ID,
    get_characters_config,
    get_emotion_media_data,
    get_events_data,
    reload_all_static_configs,
)
from services.gdrive_sync import (
    code_watch_loop,
    drive_sync_loop,
    restore_missing_logs_from_drive_sync,
    sync_code_if_changed_sync,
    sync_data_files_to_drive_sync,
    sync_knowledge_to_drive_sync,
    upload_log_to_drive_sync,
)
from services.media_extractor import (
    EMOTION_ACK_REACTIONS,
    classify_emotion_for_media_sync,
    collect_image_attachments,
    describe_images_with_gemini_sync,
    extract_gif_urls_from_message,
    extract_links_context,
    fetch_custom_emoji_bytes,
    fetch_gif_bytes_from_url,
    fetch_sticker_and_gif_bytes,
)
from core.memory_engine import (
    append_memory,
    count_knowledge,
    delete_knowledge_by_id,
    format_relevant_knowledge,
    get_member_profiles,
    get_member_profile_by_id,
    get_recent_gossip_context,
    has_exact_quest_match,
    has_specific_knowledge_match,
    init_db,
    list_knowledge,
    record_gossip_message,
    search_historical_context,
    search_ky_ngo_context,
    search_nhan_gian_context,
    upsert_knowledge_item,
    upsert_member_ingame,
    upsert_member_profile,
)
from services.db_core import refund_stale_pending_bets
from services.schedulers import (
    auto_chat_loop,
    bangchien_schedule_loop,
    guild_reminder_loop,
    holiday_greeting_loop,
    wal_maintenance_loop,
)
from services.channel_handlers import (
    _custom_media_hash_exists,
    _handle_gossip_message,
    _handle_media_contribution,
    _handle_register_message,
    _handle_rules_or_announcement,
    _handle_sect_message,
    _handle_welcome_member,
    _is_register_channel,
    _media_contrib_lock,
    _parse_ingame_registration,
    _write_binary_file_sync,
    _write_emotion_media_atomic_sync,
)
from core.commands import (
    KnowledgePaginationView,
    _format_mediastats_report,
    _paginate_lines,
    _save_emotion_media_settings_sync,
    handle_admin_commands,
    handle_lookup_commands,
    register_slash_commands,
)
from services.utils import (
    analyze_visual_cues,
    detect_emotion_from_text,
    extract_emoji_info,
    extract_search_keywords,
    format_member_roles_str,
    get_member_roles,
    has_admin_sync_permission,
    is_web_search_allowed,
    resolve_called_characters,
    resolve_target_date_from_query,
)

last_random_chat_ts = 0.0
_MANAGED_BOT_IDS: set[int] = set()
_GUIDE_AUTHOR_COOLDOWN: dict[int, float] = {}


async def _maybe_react_to_message(message, content: str):
    allowed_react_ids = {cid for cid in (AI_TEAM_CHANNEL_ID, MEDIA_CONTRIB_CHANNEL_ID, REGISTER_CHANNEL_ID) if cid}
    ch_id = getattr(getattr(message, "channel", None), "id", 0)
    if ch_id not in allowed_react_ids:
        return
    try:
        cfg = get_emotion_media_data()
        settings = cfg.get("settings") or {}
        if not settings.get("enable_reaction", True):
            return
        chance = float(settings.get("reaction_chance", 0.35))
        emotions = cfg.get("emotions") or {}

        dual_ready = [
            (ck, get_bot_client(ck))
            for ck in ("char_1", "char_2")
            if get_bot_client(ck) is not None and getattr(get_bot_client(ck), "is_ready", lambda: False)()
        ]
        if len(dual_ready) >= 2:
            for ck, bot_cli in dual_ready:
                if random.random() >= chance:
                    continue
                emo = detect_emotion_from_text(content, char_key=ck)
                if getattr(message.author, 'id', None) in get_characters_config().get('RESPECTED_USER_IDS', set()) and emo in ('angry', 'tease'):
                    emo = 'love'
                pool = [str(r).strip() for r in ((emotions.get(emo) or {}).get("reactions") or []) if str(r).strip()]
                if not pool:
                    continue
                try:
                    pm = bot_cli.get_partial_messageable(message.channel.id).get_partial_message(message.id)
                    await pm.add_reaction(random.choice(pool))
                except Exception as _re:
                    _log.info("%s", f'[REACT] Không thể thả reaction: {_re}')
            return

        if random.random() >= chance:
            return
        emo = detect_emotion_from_text(content)
        if getattr(message.author, 'id', None) in get_characters_config().get('RESPECTED_USER_IDS', set()) and emo in ('angry', 'tease'):
            emo = 'love'
        emo_entry = emotions.get(emo) or {}
        pool = [str(r).strip() for r in (emo_entry.get("reactions") or []) if str(r).strip()]
        if pool:
            await message.add_reaction(random.choice(pool))
    except Exception as _bot_exc:
        _log.info("%s", f'[BOT-WARN] {_bot_exc}')


def _is_deep_game_question(text: str) -> bool:
    guide_kws = get_characters_config()["GUIDE_KEYWORDS"]
    return any(k in (text or "").lower() for k in guide_kws)


def _is_history_lookup_needed(text: str) -> bool:
    cfg = get_characters_config()
    low = (text or "").lower()
    if any(k in low for k in cfg["HISTORY_QUERY_KEYWORDS"]) or resolve_target_date_from_query(low) is not None:
        return True
    kws = extract_search_keywords(low, cfg["VN_STOPWORDS"])
    if kws and ("?" in low or any(w in low for w in ("ai", "gì", "đâu", "nào", "nhiêu", "tên", "phái", "chức vụ", "role"))):
        return True
    return False


def _should_catch_random_chat(text: str, has_media: bool = False) -> bool:
    global last_random_chat_ts
    clean = (text or "").strip()
    em_chk = extract_emoji_info(clean)
    if not has_media and not em_chk["has_emoji"] and (len(clean) < 4 or clean.startswith(("+", "/", "!", "."))):
        return False
    now = time.time()
    if (now - last_random_chat_ts) < RANDOM_CHAT_COOLDOWN_SEC:
        return False
    chance = max(UNMENTIONED_REPLY_CHANCE, RANDOM_CHAT_CHANCE) if (now - get_last_ai_spoke_ts()) <= FOLLOWUP_WINDOW_SEC else RANDOM_CHAT_CHANCE
    has_gif_txt = (".gif" in clean.lower()) or ("tenor.com" in clean.lower()) or ("giphy.com" in clean.lower())
    eff_chance = min(0.98, max(chance + 0.40, 0.85)) if (em_chk["has_emoji"] or has_gif_txt) else chance
    if random.random() < eff_chance:
        last_random_chat_ts = now
        return True
    return False


async def _extract_reply_context(message) -> tuple[str, str | None, object | None]:
    if not message.reference or not message.reference.message_id:
        return "", None, None
    ref_msg = message.reference.resolved
    if discord is None or not isinstance(ref_msg, discord.Message):
        try:
            ref_msg = await message.channel.fetch_message(message.reference.message_id)
        except Exception:
            return "", None, None
    ref_author = getattr(ref_msg.author, "display_name", None) or ref_msg.author.name
    ref_roles = get_member_roles(ref_msg.author)
    ref_role_str = f" [Role: {format_member_roles_str(ref_roles)}]" if ref_roles else ""
    ref_content = (ref_msg.content or "").strip()
    if not ref_content and getattr(ref_msg, "attachments", None):
        ref_content = f"[Đính kèm {len(ref_msg.attachments)} tệp]"
    if not ref_content:
        return "", None, ref_msg.author
    chars = get_characters_config()["characters"]
    low = ref_author.lower()
    ref_char = "char_1" if chars["char_1"]["name"].lower() in low else ("char_2" if chars["char_2"]["name"].lower() in low else None)
    return f" (Đang trả lời/reply lại tin nhắn trước đó của '{ref_author}'{ref_role_str}: \"{ref_content[:250]}\")", ref_char, ref_msg.author



def _resolve_mentioned_characters(content: str, message) -> tuple[list[str], str]:
    found: list[str] = []
    normalized = content or ""
    mentioned_ids: set[int] = {
        int(m) for m in re.findall(r"<@!?(\d+)>", content or "")
    }
    for u in (getattr(message, "mentions", None) or []):
        uid = getattr(u, "id", None)
        if uid is not None:
            mentioned_ids.add(int(uid))
    if not mentioned_ids:
        return found, normalized
    chars = get_characters_config()["characters"]
    for ck in ("char_1", "char_2"):
        cli = get_bot_client(ck)
        bot_uid = getattr(getattr(cli, "user", None), "id", None)
        if bot_uid is not None and int(bot_uid) in mentioned_ids:
            if ck not in found:
                found.append(ck)
            cname = chars.get(ck, {}).get("name") or ck
            normalized = re.sub(rf"<@!?{int(bot_uid)}>", f"@{cname}", normalized)
    return found, normalized


_ECONOMY_CMD_NAMES = {
    "strogiup", "strogiúp", "shelp", "smenu", "skinhte", "sgame", "s",
    "sdiemdanh", "sdaily",
    "svi", "sxu", "sbalance",
    "sanxin",
    "scauca", "sfishing", "sfish",
    "sdaomo", "smine", "smining",
    "scuahang", "sshop", "sshopban",
    "smua", "sbuy",
    "sban", "ssell",
    "stui", "skho", "sinv",
    "stangxu", "stungxu", "staixiu",
    "smotk", "smotaikhoan",
    "snganhang", "sbank", "snh",
    "sgui", "sguitien", "sdeposit",
    "srut", "sruttien", "swithdraw",
    "svay", "svaytien", "sborrow",
    "strano", "stra", "srepay",
    "sbxh", "sbxhxu", "stopxu",
    "scap", "slevel", "srank",
}
_ADMIN_CMD_EXACT = {
    "ssynclog", "ssynccode", "ssyncknowledge", "ssyncevents", "smediastats",
    "sgossip", "shealth", "susage", "ssetuptable", "sbxhchat", "stopchat", "schannels",
}
_ADMIN_CMD_PREFIXES = ("sghim ", "ssetrate ", "sforget ")
_LOOKUP_CMD_NAMES = {"svaitro", "shoso", "skienthuc", "ssyncbaodanh"}


def _is_economy_cmd_text(content: str) -> bool:
    clean = (content or "").strip()
    if not clean or clean[0] not in ("s", "S"):
        return False
    return clean.split()[0].lower() in _ECONOMY_CMD_NAMES


def _is_admin_or_lookup_cmd_text(content: str) -> bool:
    low = (content or "").strip().lower()
    if not low:
        return False
    if low in _ADMIN_CMD_EXACT or low.startswith(_ADMIN_CMD_PREFIXES):
        return True
    first = low.split()[0]
    return first in _LOOKUP_CMD_NAMES


async def _run_sync_baodanh(message) -> None:
    cnt = 0
    async for hist_msg in message.channel.history(limit=100, oldest_first=True):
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
    await message.channel.send(f"📝 Đã đồng bộ xong **{cnt}** tên ingame từ lịch sử kênh báo danh.")
    await send_bot_log(f"📝 `ssyncbaodanh`: đã đồng bộ **{cnt}** tên ingame bởi {message.author.display_name}.")



def _build_full_startup_report(synced_count: int = 0) -> str:
    """Tổng hợp 1 báo cáo khởi động đầy đủ cho toàn bộ hệ thống (không lộ secret)."""
    from pathlib import Path
    from core.config import DB_PATH, MODEL_ID, ALL_GEMINI_KEYS
    from services.db_core import get_pragma_status
    from services.gdrive_sync import is_drive_configured
    from services.discord_sender import get_bot_client

    bot_lines = []
    for key, label in (("char_1", "AI chính (char_1)"), ("char_2", "AI phụ (char_2)"), ("cmd_bot", "Bot lệnh (cmd_bot)")):
        cli = get_bot_client(key)
        if cli is not None and getattr(cli, "user", None):
            ready = "Online" if getattr(cli, "is_ready", lambda: False)() else "Đang kết nối"
            bot_lines.append(f"• **{label}**: `{cli.user}` (`{cli.user.id}`) — {ready}")
        else:
            bot_lines.append(f"• **{label}**: Chưa bật")

    pragma = {}
    try:
        pragma = get_pragma_status()
    except Exception as _pe:
        _log.info("%s", f'[STARTUP-REPORT] Không đọc được PRAGMA status: {_pe}')
        pragma = {}

    _allowed_report_tables = (
        "knowledge", "member_profiles", "economy_wallets",
        "bank_accounts", "member_activity", "user_inventory",
    )
    counts = {}
    try:
        import contextlib
        with contextlib.closing(sqlite3.connect(DB_PATH, timeout=15.0)) as conn:
            for t in _allowed_report_tables:
                try:
                    counts[t] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                except Exception as _ce:
                    _log.info("%s", f'[STARTUP-REPORT] Không đếm được bảng {t}: {_ce}')
                    counts[t] = 0
    except Exception as _dbe:
        _log.info("%s", f'[STARTUP-REPORT] Không đọc được thống kê DB: {_dbe}')

    ch_cnt, sect_cnt, tier_cnt = 13, 8, 5
    try:
        base_d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
        ch_cfg = json.loads(Path(base_d, "channels_config.json").read_text(encoding="utf-8"))
        ch_cnt = len(ch_cfg.get("channels", {}))
        sect_cfg = json.loads(Path(base_d, "sects_roles.json").read_text(encoding="utf-8"))
        sect_cnt = len(sect_cfg.get("sects", []))
        act_cfg = json.loads(Path(base_d, "activity_roles.json").read_text(encoding="utf-8"))
        tier_cnt = len(act_cfg.get("tiers", []))
    except Exception as _cfg_e:
        _log.info("%s", f'[STARTUP-REPORT] Không đọc được cấu hình đếm kênh/phái: {_cfg_e}')

    drive_st = "Đã cấu hình" if is_drive_configured() else "Chưa bật"
    key_cnt = len([k for k in (ALL_GEMINI_KEYS or []) if k])
    coin_icon = os.getenv("COIN_ICON", "🪙").strip() or "🪙"

    lines = [
        "📊 **BÁO CÁO KHỞI ĐỘNG TOÀN HỆ THỐNG — LINH LUNG BOT v5.2**",
        *bot_lines,
        "",
        f"🗄️ **Database**: schema `v{pragma.get('user_version', '?')}` | mode `{pragma.get('journal_mode', '?')}`",
        (
            f"• Tri thức: **{counts.get('knowledge', 0)}** | Hồ sơ: **{counts.get('member_profiles', 0)}** | "
            f"Ví xu: **{counts.get('economy_wallets', 0)}** | Ngân hàng: **{counts.get('bank_accounts', 0)}** | "
            f"Hoạt động: **{counts.get('member_activity', 0)}** | Túi đồ: **{counts.get('user_inventory', 0)}**"
        ),
        "",
        f"⚙️ **Cấu hình**: **{ch_cnt} kênh** | **{sect_cnt} Lưu Phái** | **{tier_cnt} bậc Level** | **{synced_count} lệnh Slash**",
        f"🤖 **AI & Tích hợp**: Model `{MODEL_ID}` | Gemini Keys: **{key_cnt}** | Drive Sync: **{drive_st}** | Biểu tượng xu: {coin_icon}",
        "🔄 **Loops nền**: auto_chat, drive_sync, code_watch, holiday, guild_reminder, bangchien",
    ]
    return "\n".join(lines)[:1900]


def create_bot(char_key: str = "char_1", is_primary: bool = True, handle_commands: bool = True):
    if discord is None:
        raise RuntimeError("Thiếu thư viện discord.py.")
    intents = discord.Intents.default()
    if is_primary:
        intents.message_content = True
        intents.messages = True
        intents.guilds = True
        intents.members = True
    bot = discord.Client(intents=intents)
    tree = app_commands.CommandTree(bot) if (is_primary and handle_commands and app_commands is not None) else None

    if tree is not None:
        register_slash_commands(tree)

    @bot.event
    async def on_ready():
        if bot.user:
            _MANAGED_BOT_IDS.add(bot.user.id)
            register_bot_client(char_key, bot)
        if not is_primary:
            _log.info("%s", f'[READY] Đã kết nối bot nhân vật {char_key}: {bot.user} (ID: {bot.user.id})')
            return
        await asyncio.to_thread(init_db)
        try:
            _refunded = await asyncio.to_thread(refund_stale_pending_bets, 120.0)
            if _refunded:
                _log.warning("[RECOVERY] Đã tự động hoàn %d cược dở dang sau khi khởi động lại.", len(_refunded))
        except Exception as _re:
            _log.warning("[RECOVERY] Lỗi hoàn cược dở dang khi khởi động: %s", _re)
        await asyncio.to_thread(restore_missing_logs_from_drive_sync)
        k_count = await asyncio.to_thread(count_knowledge)
        _log.info("%s", f'[READY] Đăng nhập thành công: {bot.user} (ID: {bot.user.id}) | Knowledge={k_count}')
        async def _supervised_loop(name: str, coro_fn):
            while True:
                try:
                    await coro_fn(bot)
                    break
                except asyncio.CancelledError:
                    raise
                except Exception as le:
                    msg = f"⚠️ [SUPERVISOR] Vòng lặp `{name}` gặp lỗi: {le} — tự khởi động lại sau 15s."
                    _log.info("%s", msg)
                    await send_bot_log(msg)
                    await asyncio.sleep(15)

        if handle_commands and not getattr(bot, "sect_view_registered", False):
            bot.sect_view_registered = True
            try:
                bot.add_view(SectButtonPanelView())
                _log.info("%s", '[UI] Đã kích hoạt Persistent View 8 Lưu Phái.')
            except Exception as ve:
                _log.info("%s", f'[UI] Lỗi đăng ký SectButtonPanelView: {ve}')
        if not getattr(bot, "auto_loop_started", False):
            bot.auto_loop_started = True
            for _lname, _lfn in (
                ("auto_chat_loop", auto_chat_loop),
                ("drive_sync_loop", drive_sync_loop),
                ("code_watch_loop", code_watch_loop),
                ("holiday_greeting_loop", holiday_greeting_loop),
                ("guild_reminder_loop", guild_reminder_loop),
                ("bangchien_schedule_loop", bangchien_schedule_loop),
                ("wal_maintenance_loop", wal_maintenance_loop),
            ):
                _spawn_bot_task(_supervised_loop(_lname, _lfn))
            if handle_commands:
                async def _send_c1_report():
                    await asyncio.sleep(2.0)
                    await send_bot_log(_build_full_startup_report(synced_count=0), char_key=char_key)
                _spawn_bot_task(_send_c1_report())
        if tree is not None and not getattr(bot, "slash_synced", False):
            bot.slash_synced = True
            try:
                synced_cmds = await tree.sync()
                _log.info("%s", f'[SLASH] Đã đồng bộ {len(synced_cmds)} lệnh Slash.')
            except Exception as se:
                _log.info("%s", f'[SLASH] Lỗi đồng bộ lệnh Slash: {se}')

    @bot.event
    async def on_thread_create(thread):
        if not is_primary or not LIBRARY_CHANNEL_ID:
            return
        if getattr(thread, "parent_id", 0) == LIBRARY_CHANNEL_ID:
            try:
                await thread.join()
            except Exception as te:
                _log.info("%s", f"[THREAD] Không join được thread {getattr(thread, 'id', '?')}: {te}")

    @bot.event
    async def on_member_join(member):
        if not is_primary or member.bot:
            return
        await _handle_welcome_member(member, bot=bot)

    @bot.event
    async def on_member_update(before, after):
        if not is_primary or after.bot:
            return
        if getattr(before, "roles", None) == getattr(after, "roles", None) and getattr(before, "display_name", "") == getattr(after, "display_name", ""):
            return
        try:
            roles_str = format_member_roles_str(get_member_roles(after))
            dname = getattr(after, "display_name", None) or after.name
            await asyncio.to_thread(upsert_member_profile, dname, str(after.id), roles_str)
        except Exception as me:
            _log.info("%s", f"[MEMBER_UPDATE] Lỗi đồng bộ role cho {getattr(after, 'id', '?')}: {me}")

    @bot.event
    async def on_message_edit(before, after):
        if not is_primary or not after or not after.author or after.author.id == bot.user.id or after.author.id in _MANAGED_BOT_IDS or after.webhook_id is not None:
            return
        if (before.content or "") == (after.content or ""):
            return
        if _is_register_channel(after.channel):
            await _handle_register_message(after, is_edit=True)

    @bot.event
    async def on_message(message):
        if not is_primary or getattr(message.author, "bot", False) or message.author.id == bot.user.id or message.author.id in _MANAGED_BOT_IDS or message.webhook_id is not None:
            return
        ch_id = message.channel.id
        if BOT_LOG_CHANNEL_ID and ch_id == BOT_LOG_CHANNEL_ID:
            return
        if MEDIA_CONTRIB_CHANNEL_ID and ch_id == MEDIA_CONTRIB_CHANNEL_ID:
            await _handle_media_contribution(message)
            return
        if RULES_CHANNEL_ID and ch_id == RULES_CHANNEL_ID:
            await _handle_rules_or_announcement(message, channel_kind="rules")
            return
        if ANNOUNCEMENT_CHANNEL_ID and ch_id == ANNOUNCEMENT_CHANNEL_ID:
            await _handle_rules_or_announcement(message, channel_kind="announcement")
            return
        if _is_register_channel(message.channel):
            low_reg = (message.content or "").strip().lower()
            if low_reg == "ssyncbaodanh":
                if handle_commands and has_admin_sync_permission(message.author):
                    await _run_sync_baodanh(message)
                return
            await _handle_register_message(message, is_edit=False)
            return

        parent_id = getattr(message.channel, "parent_id", 0) or 0
        if HALL_OF_FAME_CHANNEL_ID and ch_id == HALL_OF_FAME_CHANNEL_ID:
            return
        is_admin_cmd_channel = bool(ADMIN_CMD_CHANNEL_ID and ch_id == ADMIN_CMD_CHANNEL_ID)
        is_library_channel = bool(LIBRARY_CHANNEL_ID and (ch_id == LIBRARY_CHANNEL_ID or parent_id == LIBRARY_CHANNEL_ID))
        is_sect_channel = bool(SECT_CHANNEL_ID and ch_id == SECT_CHANNEL_ID)
        is_gossip_channel = bool(GOSSIP_CHANNEL_ID and ch_id == GOSSIP_CHANNEL_ID)
        is_main_chat = bool(WATCH_CHANNEL_ID and ch_id == WATCH_CHANNEL_ID)
        is_ai_team_channel = bool(AI_TEAM_CHANNEL_ID and ch_id == AI_TEAM_CHANNEL_ID)

        if handle_commands and is_main_chat:
            _spawn_bot_task(process_hall_of_fame_activity(message, bot))
        if is_gossip_channel:
            raw_txt = (message.content or "").strip()
            if handle_commands:
                if await handle_economy_command(message, raw_txt, raw_txt.lower()):
                    return
            return
        if is_sect_channel:
            await _handle_sect_message(message)

        # Jessica & AYin CHỈ trò chuyện tại Tổ đội AI (1582430554186326076) và hóng chuyện im lặng tại Chat chung (1576380046506205194).
        allowed_chat = (is_main_chat or is_ai_team_channel)
        if not allowed_chat:
            return
        content = (message.content or "").strip()

        image_attachments = await collect_image_attachments(message)
        sticker_items = getattr(message, "stickers", None) or []
        sticker_names = [str(getattr(st, "name", "") or "").strip() for st in sticker_items if getattr(st, "name", "")]
        gif_urls = extract_gif_urls_from_message(message)
        all_visual_imgs = await fetch_sticker_and_gif_bytes(message, image_attachments, gif_urls)

        if not content and not all_visual_imgs and not sticker_names:
            return
        low_cmd = content.lower()
        if handle_commands:
            if await handle_admin_commands(message, content, low_cmd):
                return
        elif _is_admin_or_lookup_cmd_text(content):
            return

        reply_ctx, replied_char, ref_user = await _extract_reply_context(message)

        if handle_commands:
            if await handle_lookup_commands(message, content, low_cmd, bot, ref_user):
                return

        if is_admin_cmd_channel:
            return

        sender = getattr(message.author, "display_name", None) or message.author.name
        roles_str = format_member_roles_str(get_member_roles(message.author))
        await asyncio.to_thread(upsert_member_profile, sender, str(message.author.id), roles_str)
        prof = await asyncio.to_thread(get_member_profile_by_id, str(message.author.id))
        ingame_name = str((prof or {}).get("ingame_name") or "").strip()
        sect_name = str((prof or {}).get("sect") or "").strip()
        if ch_id in (AI_TEAM_CHANNEL_ID, MEDIA_CONTRIB_CHANNEL_ID, REGISTER_CHANNEL_ID):
            _spawn_bot_task(_maybe_react_to_message(message, content))

        ign_part = f" | Ingame đã khai báo: {ingame_name}" if ingame_name else ""
        sect_part = f" | Lưu phái: {sect_name}" if sect_name and sect_name.lower() not in roles_str.lower() else ""
        role_ctx = f" [Role Discord của '{sender}': {roles_str}{sect_part}{ign_part}]"
        mentioned_keys, _clean_mention_txt = _resolve_mentioned_characters(content, message)
        text_called_keys = resolve_called_characters(content)
        called_keys = list(dict.fromkeys(mentioned_keys + text_called_keys)) or ([replied_char] if replied_char else [])

        vis_cues = analyze_visual_cues(content, gif_urls=gif_urls, has_image_att=bool(image_attachments))
        links_ctx = await extract_links_context(content) if content else ""
        image_summary = (
            await asyncio.to_thread(describe_images_with_gemini_sync, all_visual_imgs, content)
            if all_visual_imgs
            else ""
        )

        media_parts = []
        if image_summary:
            img_names = ", ".join(x["filename"] for x in all_visual_imgs)
            media_parts.append(f"[Nội dung đọc được từ {len(all_visual_imgs)} khung hình/ảnh ({img_names})]:\n{image_summary}")
        if sticker_names:
            st_joined = ", ".join(sticker_names)
            if not any(st_joined in p for p in media_parts):
                media_parts.append(f"[Sticker gửi kèm: {st_joined}]")
        if vis_cues.get("has_emoji"):
            emo_list = ", ".join(vis_cues.get("emojis", [])[:8])
            emo_moods = ", ".join(vis_cues.get("moods", [])[:6])
            emo_desc = f" ({emo_moods})" if emo_moods else ""
            media_parts.append(f"[Biểu cảm trong tin nhắn: {emo_list}{emo_desc}]")
        if links_ctx:
            clean_link_blocks = [
                blk.strip()
                for blk in links_ctx.split("\n\n")
                if blk.strip()
                and not any(
                    err_tag in blk.lower()
                    for err_tag in (
                        "không truy cập được",
                        "không đọc được nội dung",
                        "định dạng tệp",
                        "trang trống hoặc chặn đọc tự động",
                        "403",
                        "404",
                    )
                )
            ]
            if clean_link_blocks:
                media_parts.append("[Nội dung đọc được từ liên kết đính kèm]:\n" + "\n\n".join(clean_link_blocks))
        media_ctx = "\n\n".join(media_parts)

        display_msg = _clean_mention_txt or content or (
            f"[Gửi sticker: {', '.join(sticker_names)}]"
            if sticker_names and not image_attachments
            else (
                f"[Gửi {len(image_attachments)} hình ảnh tài liệu]"
                + (f" + sticker: {', '.join(sticker_names)}" if sticker_names else "")
            )
        )
        memory_record = f"{display_msg}{reply_ctx}"
        if media_ctx:
            memory_record += f" | {media_ctx[:350]}"

        mem_label_parts = [p for p in (f"Ingame: {ingame_name}" if ingame_name else "", roles_str) if p]
        mem_sender_label = f"{sender} ({' | '.join(mem_label_parts)})"
        async with state_lock:
            await asyncio.to_thread(append_memory, mem_sender_label, memory_record, "MEMBER")

        learn_source_text = "\n".join(p for p in (content, image_summary, links_ctx) if p)
        if is_main_chat:
            if display_msg and len(display_msg.strip()) >= 3 and not display_msg.strip().startswith(("/", "!", ".")):
                await asyncio.to_thread(
                    record_gossip_message,
                    sender,
                    roles_str,
                    display_msg,
                    ingame_name,
                    "Chat chung",
                    sect_name,
                )
            # Âm thầm học kiến thức CÓ CHỌN LỌC trên Chat chung (không kích hoạt bởi emoji/sticker đơn thuần).
            if should_attempt_learning(learn_source_text):
                _spawn_bot_task(learn_from_message_bg(sender, learn_source_text, roles_str))
            # Chỉ hóng chuyện & học có chọn lọc ở Chat chung (1576380046506205194), KHÔNG gửi tin trả lời chen vào kênh này.
            return

        if media_ctx or should_attempt_learning(learn_source_text):
            _spawn_bot_task(learn_from_message_bg(sender, learn_source_text, roles_str))

        stopwords = get_characters_config()["VN_STOPWORDS"]
        need_history = await asyncio.to_thread(_is_history_lookup_needed, content)
        archive_ctx = await asyncio.to_thread(search_historical_context, content, stopwords) if need_history else ""
        if WATCH_CHANNEL_ID and any(k in content.lower() for k in ("chat chung", "kênh chung", "trà quán", "luận đạo", "bên kia", "hóng", "bàn gì", "nói gì")):
            gossip_now = await asyncio.to_thread(get_recent_gossip_context, 6)
            if gossip_now:
                archive_ctx = f"{archive_ctx}\n[TIN MỚI HÓNG TỪ CHAT CHUNG ({WATCH_CHANNEL_ID})]:\n{gossip_now}".strip()
        q_lookup = learn_source_text or content
        ky_ngo_ctx, ky_ngo_is_list = await asyncio.to_thread(search_ky_ngo_context, content)
        ng_ctx, ng_is_list = await asyncio.to_thread(search_nhan_gian_context, content)
        is_full_list_req = ky_ngo_is_list or ng_is_list or any(
            k in content.lower()
            for k in ("băng quỳnh", "tọa độ", "toạ độ", "danh sách", "toàn bộ", "tất cả", "tổng hợp")
        )
        k_limit = 12 if is_full_list_req else 6
        knowledge_ctx = await asyncio.to_thread(format_relevant_knowledge, q_lookup, stopwords, k_limit)
        local_map_ctx = "\n\n".join(c for c in (ky_ngo_ctx, ng_ctx) if c)
        if local_map_ctx:
            knowledge_ctx = f"{local_map_ctx}\n\n{knowledge_ctx}".strip() if knowledge_ctx else local_map_ctx

        has_spec = bool(local_map_ctx) or await asyncio.to_thread(has_specific_knowledge_match, q_lookup, stopwords)
        need_web_lookup = (
            is_web_search_allowed(content, has_media=bool(image_summary or links_ctx))
            and ((_is_deep_game_question(content) or "?" in content) and not has_spec)
        )
        if need_web_lookup:
            discovered_ctx = await auto_discover_knowledge_if_missing(
                q_lookup,
                context_text=archive_ctx,
                speaker=sender,
                has_media=bool(image_summary or links_ctx),
            )
            if discovered_ctx:
                if knowledge_ctx:
                    if discovered_ctx not in knowledge_ctx:
                        knowledge_ctx = f"{discovered_ctx}\n{knowledge_ctx}".strip()
                else:
                    knowledge_ctx = discovered_ctx

        is_exact_quest = await asyncio.to_thread(has_exact_quest_match, content)
        is_guide = is_library_channel or _is_deep_game_question(content) or is_exact_quest
        ground_rule = (
            " [QUY TẮC SỰ THẬT: Chỉ nêu tọa độ (x, y), tên NPC, vật phẩm, kỹ năng và các bước thực hiện CÓ THẬT trong phần Tri thức ở trên; "
            "TUYỆT ĐỐI KHÔNG tự bịa thêm chiêu thức, tin đồn hay bước làm ngoài dữ liệu đã cung cấp; "
            "nếu chưa có tọa độ số thì phải nói thẳng là hiện chưa tra được tọa độ số chính xác] "
        )
        guide_prefix = (
            "[CHẾ ĐỘ LIỆT KÊ ĐẦY ĐỦ DỮ LIỆU - XUẤT TOÀN BỘ TỪNG KHU VỰC, TỪNG TỌA ĐỘ VÀ CHI TIẾT CÓ TRONG PHẦN TRI THỨC Ở TRÊN THÀNH CÁC GẠCH ĐẦU DÒNG RÕ RÀNG]: "
            if (is_guide and is_full_list_req)
            else (
                "[CHẾ ĐỘ TRA CỨU NHIỆM VỤ CHI TIẾT - BẮT BUỘC TRÌNH BÀY ĐẦY ĐỦ TỪ DỮ LIỆU KHO MAP: Tên & Loại/Phẩm cấp, Khu vực & Tọa độ, Điều kiện kích hoạt/Tiền đề (nếu có), và Cách thực hiện/Kết cục thành các gạch đầu dòng rõ ràng; KHÔNG được chỉ trả lời 1 câu nói đùa, KHÔNG được tự bịa thêm bước làm/kỹ năng ngoài dữ liệu kho map, vẫn giữ đúng giọng điệu nhân vật]: "
                if is_exact_quest
                else (
                    "[CHẾ ĐỘ HƯỚNG DẪN CHI TIẾT - TRẢ LỜI ĐẦY ĐỦ CÁC MỤC LIÊN QUAN THÀNH GẠCH ĐẦU DÒNG RÕ RÀNG, VẪN GIỮ ĐÚNG GIỌNG ĐIỆU NHÂN VẬT]: "
                    if is_guide
                    else ""
                )
            )
        )
        history_prefix = (
            "[CHẾ ĐỘ TRA CỨU LỊCH SỬ - Dựa vào dữ liệu nhật ký lịch sử và tri thức đã lưu ở trên để trả lời chính xác ai đã nói gì/vào lúc nào]: "
            if archive_ctx
            else ""
        )
        is_respected = getattr(message.author, "id", None) in get_characters_config().get("RESPECTED_USER_IDS", set())
        respect_prefix = (
            f"[NGOẠI LỆ TÔN KÍNH BẮT BUỘC: '{sender}' là nhân vật đặc biệt được tôn kính — TUYỆT ĐỐI KHÔNG được vô lễ, đanh đá, hăm dọa kiếm/roi hay trêu chọc quá trớn; hãy trả lời thật lễ phép, dịu dàng, tôn trọng và ân cần]: "
            if is_respected
            else ""
        )

        if called_keys:
            for ck in called_keys:
                inst = (
                    f"{respect_prefix}{guide_prefix}{history_prefix}Thành viên '{sender}'{role_ctx} đang gọi bạn và nhắn: \"{display_msg}\". "
                    "Hãy phản hồi trực tiếp, đúng trọng tâm và nhắc tên/chức vụ tự nhiên nếu phù hợp."
                )
                _spawn_bot_task(
                    speak_as(
                        ck,
                        inst,
                        mention_user_ids=[message.author.id],
                        is_guide=is_guide,
                        log_tag="AI_CALLED",
                        archive_context=archive_ctx,
                        knowledge_context=knowledge_ctx,
                        media_context=media_ctx,
                        image_attachments=image_attachments,
                        target_channel_id=ch_id,
                    )
                )
            return

        if any(k in content.lower() for k in ("băng quỳnh", "toạ độ băng quỳnh", "tọa độ băng quỳnh")):
            all_k = await asyncio.to_thread(list_knowledge, MAX_KNOWLEDGE_ITEMS)
            bq_facts = []
            seen_b = set()
            for x in all_k:
                subj = str(x.get("subject", "")).strip()
                fact = str(x.get("fact", "")).strip()
                if "băng quỳnh" in f"{subj} {fact}".lower():
                    line = f"• **{subj}**: {fact}" if subj else f"• {fact}"
                    if line not in seen_b:
                        seen_b.add(line)
                        bq_facts.append(line)
            if bq_facts:
                chars = get_characters_config()["characters"]
                spk_key = random.choice(["char_1", "char_2"])
                header = f"<@{message.author.id}> **Côn Lôn Băng Quỳnh (7 khu vực — 60/60 điểm):**\n"
                chunks, cur = [], header
                for line in bq_facts:
                    candidate = f"{cur}\n{line}".strip() if cur != header else f"{header}{line}"
                    if len(candidate) <= 1880:
                        cur = candidate
                    else:
                        chunks.append(cur)
                        cur = f"**{chars[spk_key]['name']} (tiếp):**\n{line}"
                if cur.strip():
                    chunks.append(cur)

                sent_any = False
                for idx, ch_txt in enumerate(chunks):
                    if await send_webhook(spk_key, ch_txt, mention_user_ids=[message.author.id] if idx == 0 else None, target_channel_id=ch_id):
                        sent_any = True
                if sent_any:
                    async with state_lock:
                        await asyncio.to_thread(append_memory, chars[spk_key]["name"], f"[Gửi danh sách Côn Lôn Băng Quỳnh cho {sender}]", "AI_LIST")
                return

        if is_guide or need_history or vis_cues["has_visual"] or _should_catch_random_chat(content, has_media=bool(media_ctx or vis_cues["has_visual"])):
            if is_guide:
                now_mono = time.monotonic()
                if len(_GUIDE_AUTHOR_COOLDOWN) > 200:
                    _GUIDE_AUTHOR_COOLDOWN.clear()
                last_g = _GUIDE_AUTHOR_COOLDOWN.get(message.author.id, 0.0)
                if (now_mono - last_g) < 6.0:
                    return
                _GUIDE_AUTHOR_COOLDOWN[message.author.id] = now_mono
            inst = (
                f"{respect_prefix}{guide_prefix}{history_prefix}{ground_rule} Thành viên '{sender}'{role_ctx} vừa gửi trên kênh: \"{display_msg}\". "
                f"Hãy chủ động bắt nhịp trò chuyện tự nhiên với '{sender}'."
            )
            _spawn_bot_task(
                speak_as(
                    random.choice(["char_1", "char_2"]),
                    inst,
                    mention_user_ids=[message.author.id],
                    is_guide=is_guide,
                    log_tag="AI_RANDOM",
                    archive_context=archive_ctx,
                    knowledge_context=knowledge_ctx,
                    media_context=media_ctx,
                    image_attachments=image_attachments,
                    target_channel_id=ch_id,
                )
            )

    return bot


def create_command_bot(char_key: str = "cmd_bot"):
    """Bot chuyên dụng (Linh Lung) CHỈ chạy toàn bộ lệnh: cmd, kinh tế, tra cứu, slash command, ssyncbaodanh & bảng nút 8 lưu phái."""
    if discord is None:
        raise RuntimeError("Thiếu thư viện discord.py.")
    intents = discord.Intents.default()
    intents.message_content = True
    intents.messages = True
    intents.guilds = True
    intents.members = True
    bot = discord.Client(intents=intents)
    tree = app_commands.CommandTree(bot) if app_commands is not None else None

    if tree is not None:
        register_slash_commands(tree)

    @bot.event
    async def on_ready():
        if bot.user:
            _MANAGED_BOT_IDS.add(bot.user.id)
            register_bot_client(char_key, bot)
        await asyncio.to_thread(init_db)
        _log.info("%s", f'[READY] Đã kết nối bot lệnh {char_key}: {bot.user} (ID: {bot.user.id})')
        if not getattr(bot, "sect_view_registered", False):
            bot.sect_view_registered = True
            try:
                bot.add_view(SectButtonPanelView())
                _log.info("%s", '[UI] Linh Lung đã kích hoạt Persistent View 8 Lưu Phái.')
            except Exception as ve:
                _log.info("%s", f'[UI] Lỗi đăng ký SectButtonPanelView trên bot lệnh: {ve}')
        synced_n = getattr(bot, "slash_synced_count", 0)
        if tree is not None and not getattr(bot, "slash_synced", False):
            bot.slash_synced = True
            try:
                synced_cmds = await tree.sync()
                synced_n = len(synced_cmds)
                bot.slash_synced_count = synced_n
                _log.info("%s", f'[SLASH] Linh Lung đã đồng bộ {synced_n} lệnh Slash.')
            except Exception as se:
                _log.info("%s", f'[SLASH] Lỗi đồng bộ lệnh Slash trên bot lệnh: {se}')
        if not getattr(bot, "cmd_boot_logged", False):
            bot.cmd_boot_logged = True
            async def _delayed_full_report(_n=synced_n):
                await asyncio.sleep(2.0)
                await send_bot_log(_build_full_startup_report(synced_count=_n), char_key=char_key)
            _spawn_bot_task(_delayed_full_report())

    @bot.event
    async def on_message(message):
        if message.author.bot or (bot.user and message.author.id == bot.user.id) or message.author.id in _MANAGED_BOT_IDS or message.webhook_id is not None:
            return
        ch_id = message.channel.id
        if BOT_LOG_CHANNEL_ID and ch_id == BOT_LOG_CHANNEL_ID:
            return
        if _is_register_channel(message.channel):
            low_reg = (message.content or "").strip().lower()
            if low_reg == "ssyncbaodanh" and has_admin_sync_permission(message.author):
                await _run_sync_baodanh(message)
            return
        if HALL_OF_FAME_CHANNEL_ID and ch_id == HALL_OF_FAME_CHANNEL_ID:
            return
        if (MEDIA_CONTRIB_CHANNEL_ID and ch_id == MEDIA_CONTRIB_CHANNEL_ID) or (RULES_CHANNEL_ID and ch_id == RULES_CHANNEL_ID) or (ANNOUNCEMENT_CHANNEL_ID and ch_id == ANNOUNCEMENT_CHANNEL_ID):
            return

        parent_id = getattr(message.channel, "parent_id", 0) or 0
        is_admin_cmd_channel = bool(ADMIN_CMD_CHANNEL_ID and ch_id == ADMIN_CMD_CHANNEL_ID)
        is_library_channel = bool(LIBRARY_CHANNEL_ID and (ch_id == LIBRARY_CHANNEL_ID or parent_id == LIBRARY_CHANNEL_ID))
        is_sect_channel = bool(SECT_CHANNEL_ID and ch_id == SECT_CHANNEL_ID)
        is_gossip_channel = bool(GOSSIP_CHANNEL_ID and ch_id == GOSSIP_CHANNEL_ID)
        is_main_chat = bool(WATCH_CHANNEL_ID and ch_id == WATCH_CHANNEL_ID)
        is_ai_team_channel = bool(AI_TEAM_CHANNEL_ID and ch_id == AI_TEAM_CHANNEL_ID)

        if is_main_chat:
            _spawn_bot_task(process_hall_of_fame_activity(message, bot))

        allowed_cmd_ch = (is_main_chat or is_admin_cmd_channel or is_library_channel or is_sect_channel or is_gossip_channel or is_ai_team_channel)
        if not allowed_cmd_ch:
            return

        content = (message.content or "").strip()
        if not content:
            return
        low_cmd = content.lower()

        if is_gossip_channel:
            if await handle_economy_command(message, content, low_cmd):
                return

        if await handle_admin_commands(message, content, low_cmd):
            return

        if _is_admin_or_lookup_cmd_text(content):
            _, _, ref_user = await _extract_reply_context(message)
            if await handle_lookup_commands(message, content, low_cmd, bot, ref_user):
                return

    return bot
