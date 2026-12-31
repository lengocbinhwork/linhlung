import asyncio
import hashlib
import json
import os
import random
import re
import sqlite3
import time
from typing import Any

from core.admin_panel import ensure_admin_panel, register_admin_panel_view
from core.game_hub_panel import ensure_game_hub_panel, register_game_hub_view
from core.lookup_hub_panel import ensure_lookup_hub_panel, register_lookup_hub_view
from core.logger_setup import get_logger
from shared.app_state import get_state
from shared.errors import (
    DB_ERRORS,
    DB_IO_ERRORS,
    DISCORD_ERRORS,
    DISCORD_VIEW_ERRORS,
    JSON_ERRORS,
)

_log = get_logger("bot")
_BG_BOT_TASKS: set[asyncio.Task] = set()


def _spawn_bot_task(coro, loop=None):
    """Tạo task nền có strong-ref; an toàn cả khi gọi ngoài event loop (test/CLI)."""
    try:
        target_loop = loop or asyncio.get_running_loop()
    except RuntimeError:
        _log.debug("[BG] Không có event loop đang chạy, bỏ qua tác vụ nền")
        close = getattr(coro, "close", None)
        if callable(close):
            close()
        return None
    t = target_loop.create_task(coro)
    _BG_BOT_TASKS.add(t)
    t.add_done_callback(_BG_BOT_TASKS.discard)
    return t

try:
    import discord
    from discord import app_commands
except ImportError:
    discord = None  # type: ignore[assignment]
    app_commands = None  # type: ignore[assignment]

from services.discord_sender import send_bot_log
from community.community_features import (
    SectButtonPanelView,
    handle_economy_command,
    process_hall_of_fame_activity,
)
import community.game_panels  # noqa: F401  # đăng ký hook panel command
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
                except DISCORD_ERRORS as _re:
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
    clean = (text or "").strip()
    em_chk = extract_emoji_info(clean)
    if not has_media and not em_chk["has_emoji"] and (len(clean) < 4 or clean.startswith(("+", "/", "!", "."))):
        return False
    now = time.time()
    if (now - get_state().last_random_chat_ts) < RANDOM_CHAT_COOLDOWN_SEC:
        return False
    chance = max(UNMENTIONED_REPLY_CHANCE, RANDOM_CHAT_CHANCE) if (now - get_last_ai_spoke_ts()) <= FOLLOWUP_WINDOW_SEC else RANDOM_CHAT_CHANCE
    has_gif_txt = (".gif" in clean.lower()) or ("tenor.com" in clean.lower()) or ("giphy.com" in clean.lower())
    eff_chance = min(0.98, max(chance + 0.40, 0.85)) if (em_chk["has_emoji"] or has_gif_txt) else chance
    if random.random() < eff_chance:
        get_state().last_random_chat_ts = now
        return True
    return False


async def _extract_reply_context(message) -> tuple[str, str | None, object | None]:
    if not message.reference or not message.reference.message_id:
        return "", None, None
    ref_msg = message.reference.resolved
    if discord is None or not isinstance(ref_msg, discord.Message):
        try:
            ref_msg = await message.channel.fetch_message(message.reference.message_id)
        except DISCORD_ERRORS:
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
def _admin_command_names() -> set[str]:
    """Hợp các bảng lệnh quản trị chuẩn từ ``core.commands`` (một nguồn duy nhất).

    Trước đây bot.py giữ bản chép tay nên 6 lệnh tiền tệ (sadmintien/sadminquall/
    scongxu/struxu/sadminxu/ssetupadmin) không được chặn khỏi AI -> AI trả lời công
    khai các lệnh quản trị ngay trong kênh chat chính.
    """
    from core.commands import ADMIN_GROUP_CMDS, ADMIN_GROUP_EXACT_CURRENCY

    return set(ADMIN_GROUP_CMDS) | set(ADMIN_GROUP_EXACT_CURRENCY)


_ADMIN_CMD_EXACT = {
    "ssynclog", "ssynccode", "ssyncknowledge", "ssyncevents", "smediastats",
    "sgossip", "shealth", "susage", "ssetuptable", "sbxhchat", "stopchat", "schannels",
}
_ADMIN_CMD_PREFIXES = ("sghim ", "ssetrate ", "sforget ")
_LOOKUP_CMD_NAMES = {"svaitro", "shoso", "skienthuc", "ssyncbaodanh"}


_ECONOMY_CMD_CACHE: set[str] | None = None


def _economy_cmd_names() -> set[str]:
    """Tên lệnh kinh tế = alias tĩnh ∪ bảng dispatch thật của economy_cmd_service.

    Bảng chép tay trước đây đã trôi 45 lệnh (snv/sls/schatcay/... không được nhận là
    lệnh kinh tế). Hợp với ``_DISPATCH_TABLE`` để không bao giờ lệch lần nữa.
    """
    global _ECONOMY_CMD_CACHE
    if _ECONOMY_CMD_CACHE is None:
        names = set(_ECONOMY_CMD_NAMES)
        try:
            from community.economy_cmd_service import _DISPATCH_TABLE

            names |= set(_DISPATCH_TABLE)
        except ImportError:  # pragma: no cover - môi trường tối giản
            _log.debug("[ECON] Không import được _DISPATCH_TABLE, dùng alias tĩnh")
        _ECONOMY_CMD_CACHE = names
    return _ECONOMY_CMD_CACHE


def _is_economy_cmd_text(content: str) -> bool:
    clean = (content or "").strip()
    if not clean or clean[0] not in ("s", "S"):
        return False
    return clean.split()[0].lower() in _economy_cmd_names()



def _register_persistent_ui(bot: Any, *, handle_commands: bool = True) -> None:
    """Đăng ký Persistent View + phát bảng, chỉ bật cờ khi đăng ký THÀNH CÔNG.

    Trước đây cờ ``*_registered`` được gán ``True`` trước khi gọi ``add_view`` nên một
    lỗi thoáng qua (reconnect, View lỗi) làm panel chết vĩnh viễn: on_ready lần sau thấy
    cờ đã bật nên không thử lại, phải restart cả tiến trình.
    """
    if handle_commands and not getattr(bot, "admin_panel_registered", False):
        bot.admin_panel_registered = bool(register_admin_panel_view(bot))
        if bot.admin_panel_registered:
            _log.info("%s", '[UI] Đã đăng ký Persistent View Bảng Điều Khiển Admin.')
            _spawn_bot_task(ensure_admin_panel(bot))
    if handle_commands and not getattr(bot, "hubs_registered", False):
        game_ok = bool(register_game_hub_view(bot))
        lookup_ok = bool(register_lookup_hub_view(bot))
        bot.hubs_registered = game_ok and lookup_ok
        if game_ok:
            _log.info("%s", '[UI] Đã đăng ký Persistent View Bảng Giải Trí Đường.')
        if lookup_ok:
            _log.info("%s", '[UI] Đã đăng ký Persistent View Bảng Tra Cứu.')
        if game_ok:
            _spawn_bot_task(ensure_game_hub_panel(bot))
        if lookup_ok:
            _spawn_bot_task(ensure_lookup_hub_panel(bot))


def _is_admin_or_lookup_cmd_text(content: str) -> bool:
    low = (content or "").strip().lower()
    if not low:
        return False
    if low in _ADMIN_CMD_EXACT or low.startswith(_ADMIN_CMD_PREFIXES):
        return True
    head = (low.split() or [""])[0]
    if head in _admin_command_names():
        return True
    from core.commands import ADMIN_GROUP_PREFIXES

    if low.startswith(tuple(ADMIN_GROUP_PREFIXES)):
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
    except DB_ERRORS as _pe:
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
                except DB_ERRORS as _ce:
                    _log.info("%s", f'[STARTUP-REPORT] Không đếm được bảng {t}: {_ce}')
                    counts[t] = 0
    except DB_ERRORS as _dbe:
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
    except JSON_ERRORS as _cfg_e:
        _log.info("%s", f'[STARTUP-REPORT] Không đọc được cấu hình đếm kênh/phái: {_cfg_e}')

    drive_st = "Đã cấu hình" if is_drive_configured() else "Chưa bật"
    key_cnt = len([k for k in (ALL_GEMINI_KEYS or []) if k])
    coin_icon = (os.getenv("NGANPHIEU_ICON") or os.getenv("COIN_ICON") or "🪙").strip() or "🪙"

    lines = [
        "📊 **BÁO CÁO KHỞI ĐỘNG TOÀN HỆ THỐNG — LINH LUNG BOT v5.2**",
        *bot_lines,
        "",
        f"🗄️ **Database**: schema `v{pragma.get('user_version', '?')}` | mode `{pragma.get('journal_mode', '?')}`",
        (
            f"• Tri thức: **{counts.get('knowledge', 0)}** | Hồ sơ: **{counts.get('member_profiles', 0)}** | "
            f"Ví Ngân phiếu: **{counts.get('economy_wallets', 0)}** | Ngân hàng: **{counts.get('bank_accounts', 0)}** | "
            f"Hoạt động: **{counts.get('member_activity', 0)}** | Túi đồ: **{counts.get('user_inventory', 0)}**"
        ),
        "",
        f"⚙️ **Cấu hình**: **{ch_cnt} kênh** | **{sect_cnt} Lưu Phái** | **{tier_cnt} bậc Level** | **{synced_count} lệnh Slash**",
        f"🤖 **AI & Tích hợp**: Model `{MODEL_ID}` | Gemini Keys: **{key_cnt}** | Drive Sync: **{drive_st}** | Biểu tượng Ngân phiếu: {coin_icon}",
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
            from services.fts_search import index_json_knowledge_sources
            _fts_counts = await asyncio.to_thread(index_json_knowledge_sources)
            _log.info("[FTS5] Đã lập chỉ mục tự động: %s", _fts_counts)
        except (sqlite3.Error, OSError, ValueError) as _fe:
            _log.warning("[FTS5] Lỗi lập chỉ mục tự động khi khởi động: %s", _fe)
        try:
            _refunded = await asyncio.to_thread(refund_stale_pending_bets, 120.0)
            if _refunded:
                _log.warning("[RECOVERY] Đã tự động hoàn %d cược dở dang sau khi khởi động lại.", len(_refunded))
        except DB_ERRORS as _re:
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
            try:
                bot.add_view(SectButtonPanelView())
                bot.sect_view_registered = True
                _log.info("%s", '[UI] Đã kích hoạt Persistent View 8 Lưu Phái.')
            except DISCORD_VIEW_ERRORS as ve:
                _log.info("%s", f'[UI] Lỗi đăng ký SectButtonPanelView: {ve}')
        _register_persistent_ui(bot, handle_commands=handle_commands)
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
            try:
                synced_cmds = await tree.sync()
                bot.slash_synced = True
                _log.info("%s", f'[SLASH] Đã đồng bộ {len(synced_cmds)} lệnh Slash.')
            except DISCORD_ERRORS as se:
                _log.info("%s", f'[SLASH] Lỗi đồng bộ lệnh Slash: {se}')

    @bot.event
    async def on_thread_create(thread):
        if not is_primary or not LIBRARY_CHANNEL_ID:
            return
        if getattr(thread, "parent_id", 0) == LIBRARY_CHANNEL_ID:
            try:
                await thread.join()
            except DISCORD_ERRORS as te:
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
        except DB_IO_ERRORS as me:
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
        import sys as _sys
        from core.bot_message_service import process_bot_message
        await process_bot_message(
            _sys.modules[__name__],
            bot,
            message,
            char_key=char_key,
            is_primary=is_primary,
            handle_commands=handle_commands,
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
            try:
                bot.add_view(SectButtonPanelView())
                bot.sect_view_registered = True
                _log.info("%s", '[UI] Linh Lung đã kích hoạt Persistent View 8 Lưu Phái.')
            except DISCORD_VIEW_ERRORS as ve:
                _log.info("%s", f'[UI] Lỗi đăng ký SectButtonPanelView trên bot lệnh: {ve}')
        _register_persistent_ui(bot, handle_commands=True)
        synced_n = getattr(bot, "slash_synced_count", 0)
        if tree is not None and not getattr(bot, "slash_synced", False):
            try:
                synced_cmds = await tree.sync()
                bot.slash_synced = True
                synced_n = len(synced_cmds)
                bot.slash_synced_count = synced_n
                _log.info("%s", f'[SLASH] Linh Lung đã đồng bộ {synced_n} lệnh Slash.')
            except DISCORD_ERRORS as se:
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

        if await handle_admin_commands(message, content, low_cmd, bot):
            return

        if _is_admin_or_lookup_cmd_text(content):
            _, _, ref_user = await _extract_reply_context(message)
            if await handle_lookup_commands(message, content, low_cmd, bot, ref_user):
                return

    return bot
