import asyncio
import hashlib
import json
import os
import re
from dataclasses import dataclass, field

from shared.logger_setup import get_logger
from shared.errors import DB_IO_ERRORS, DISCORD_ERRORS, JSON_ERRORS, NET_ERRORS

_log = get_logger("channel_handlers")
_BG_CH_TASKS: set[asyncio.Task] = set()


def _spawn_ch_task(coro):
    t = asyncio.create_task(coro)
    _BG_CH_TASKS.add(t)
    t.add_done_callback(_BG_CH_TASKS.discard)
    return t

try:
    import discord
except ImportError:
    discord = None  # type: ignore[assignment]

from shared.config import (
    ADMIN_LEADER_ROLE_IDS,
    CUSTOM_MEDIA_DIR,
    EMOTION_MEDIA_FILE,
    MAX_IMAGE_BYTES,
    REGISTER_CHANNEL_ID,
    get_emotion_media_data,
    reload_all_static_configs,
)
from services.media_extractor import (
    EMOTION_ACK_REACTIONS,
    classify_emotion_for_media_sync,
    collect_image_attachments,
    compute_dhash,
    compute_sha256_short,
    dhash_distance,
    evaluate_media_for_collection,
    extract_gif_urls_from_message,
    fetch_custom_emoji_bytes,
    fetch_gif_bytes_from_url,
    normalize_media_url,
)
from shared.runtime_hooks import upsert_member_ingame
from services.web_research import (
    learn_from_message_bg,
    should_attempt_learning,
)
from services.utils import (
    detect_emotion_from_text,
    extract_emoji_info,
    format_member_roles_str,
    get_member_roles,
)

_media_contrib_lock = asyncio.Lock()


def _write_binary_file_sync(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as wf:
        wf.write(data)


def _write_emotion_media_atomic_sync(em_data: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(EMOTION_MEDIA_FILE)), exist_ok=True)
    tmp_p = f"{EMOTION_MEDIA_FILE}.tmp"
    with open(tmp_p, "w", encoding="utf-8") as jf:
        json.dump(em_data, jf, ensure_ascii=False, indent=2)
    os.replace(tmp_p, EMOTION_MEDIA_FILE)
    reload_all_static_configs()


_CUSTOM_EMOJI_FULL_RE = re.compile(r"^<(a?):([a-zA-Z0-9_]+):(\d+)>$")


_ALL_MEDIA_SUBFOLDERS = ("gifs", "stickers", "memes", "icons")
_MEDIA_INDEX_FILE = os.path.join(CUSTOM_MEDIA_DIR, "media_index.json")
_DHASH_MAX_DISTANCE = 5


def _load_media_index_sync() -> dict:
    try:
        if os.path.isfile(_MEDIA_INDEX_FILE):
            with open(_MEDIA_INDEX_FILE, "r", encoding="utf-8") as rf:
                data = json.load(rf)
            if isinstance(data, dict):
                data.setdefault("sha256", [])
                data.setdefault("dhash", [])
                data.setdefault("urls", [])
                data.setdefault("emojis", [])
                return data
    except JSON_ERRORS as _idx_err:
        _log.warning("%s", f"[MEDIA-INDEX] Lỗi đọc index: {_idx_err}")
    return {"sha256": [], "dhash": [], "urls": [], "emojis": []}


def _save_media_index_atomic_sync(idx: dict) -> None:
    os.makedirs(CUSTOM_MEDIA_DIR, exist_ok=True)
    tmp_p = f"{_MEDIA_INDEX_FILE}.tmp"
    with open(tmp_p, "w", encoding="utf-8") as wf:
        json.dump(idx, wf, ensure_ascii=False, indent=2)
    os.replace(tmp_p, _MEDIA_INDEX_FILE)


def _custom_media_hash_exists(folder: str, short_hash: str) -> bool:
    """Kiểm tra hash SHA-256 trên thư mục chỉ định và toàn bộ thư mục con của CUSTOM_MEDIA_DIR."""
    marker = f"_{short_hash}."
    scan_dirs = [folder] if folder else []
    for sub in _ALL_MEDIA_SUBFOLDERS:
        cand = os.path.join(CUSTOM_MEDIA_DIR, sub)
        if cand not in scan_dirs:
            scan_dirs.append(cand)
    for d in scan_dirs:
        if os.path.isdir(d) and any(marker in fn for fn in os.listdir(d)):
            return True
    return False


def _is_duplicate_dhash(dhash_val: str | None, existing_dhashes: list[str]) -> bool:
    if not dhash_val:
        return False
    for old_h in existing_dhashes:
        if dhash_distance(dhash_val, old_h) <= _DHASH_MAX_DISTANCE:
            return True
    return False


@dataclass
class _MediaIngestState:
    """Trạng thái dùng chung khi thu thập media (index + bộ đếm + danh sách cảm xúc mới)."""
    idx: dict
    known_hashes: set[str]
    known_dhashes: list[str]
    known_urls: set[str]
    known_emojis: set[str]
    added_emotions: list[str] = field(default_factory=list)
    skipped_dup: int = 0
    skipped_filtered: int = 0
    idx_changed: bool = False


def _record_media_hash(state: _MediaIngestState, short_hash: str, dhash_val: str | None) -> None:
    state.known_hashes.add(short_hash)
    state.idx.setdefault("sha256", []).append(short_hash)
    if dhash_val:
        state.known_dhashes.append(dhash_val)
        state.idx.setdefault("dhash", []).append(dhash_val)
    state.idx_changed = True


async def _ingest_one_attachment(state: _MediaIngestState, img: dict, content: str, sender: str) -> None:
    """Bước 1a: một file đính kèm (chỉ meme, icon, sticker, gif, ảnh động)."""
    raw = img.get("bytes") or b""
    if not raw:
        return
    mime = (img.get("mime_type") or "image/png").lower()
    fname = (img.get("filename") or "media.png").lower()
    accepted, category, reason = await asyncio.to_thread(
        evaluate_media_for_collection, raw, mime, fname, content, False, False
    )
    if not accepted:
        state.skipped_filtered += 1
        _log.info("%s", f"[MEDIA-SKIP] {sender} -> loại bỏ {fname} ({reason})")
        return
    ext_raw = os.path.splitext(fname)[1]
    if category == "gifs":
        ext = ".apng" if ext_raw == ".apng" else (".webp" if "webp" in mime else ".gif")
    else:
        ext = ext_raw if ext_raw in (".png", ".webp", ".jpg", ".jpeg") else ".png"
    short_hash = compute_sha256_short(raw)
    folder = os.path.join(CUSTOM_MEDIA_DIR, category)
    if short_hash in state.known_hashes or _custom_media_hash_exists(folder, short_hash):
        state.skipped_dup += 1
        return
    dhash_val = await asyncio.to_thread(compute_dhash, raw) if category != "gifs" else None
    if _is_duplicate_dhash(dhash_val, state.known_dhashes):
        state.skipped_dup += 1
        _log.info("%s", f"[MEDIA-DUP] {sender} -> trùng hình ảnh (dHash) {fname}")
        return
    os.makedirs(folder, exist_ok=True)
    emo = await asyncio.to_thread(classify_emotion_for_media_sync, raw, mime, f"{content} {fname}")
    out_path = os.path.join(folder, f"{emo}_{short_hash}{ext}")
    await asyncio.to_thread(_write_binary_file_sync, out_path, raw)
    _record_media_hash(state, short_hash, dhash_val)
    state.added_emotions.append(emo)
    _log.info("%s", f"[MEDIA-CONTRIB] {sender} -> {category}/{os.path.basename(out_path)} ({emo})")


async def _ingest_one_sticker(state: _MediaIngestState, st, message, content: str, sender: str, aiohttp) -> None:
    """Bước 1b: một Discord sticker (bỏ qua Lottie JSON)."""
    st_url = getattr(st, "url", None)
    st_name = str(getattr(st, "name", "") or "").strip()
    from services.media_extractor import _is_safe_public_url, _read_bounded_bytes
    if (
        not isinstance(st_url, str)
        or not st_url.startswith(("http://", "https://"))
        or aiohttp is None
        or not _is_safe_public_url(st_url)
    ):
        return
    low_u = st_url.lower().split("?")[0]
    if low_u.endswith(".json"):
        return
    ext = os.path.splitext(low_u)[1]
    if ext not in (".png", ".apng", ".gif", ".webp"):
        ext = ".png"
    mime = "image/gif" if ext == ".gif" else ("image/webp" if ext == ".webp" else "image/png")
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as sess:
            async with sess.get(st_url, allow_redirects=False) as resp:
                if resp.status != 200:
                    return
                sbytes = await _read_bounded_bytes(resp, MAX_IMAGE_BYTES)
    except NET_ERRORS as st_err:
        _log.info("%s", f"[MEDIA-CONTRIB] Bỏ qua sticker lỗi {st_name}: {st_err}")
        return
    if not sbytes:
        return
    short_hash = compute_sha256_short(sbytes)
    folder = os.path.join(CUSTOM_MEDIA_DIR, "stickers")
    if short_hash in state.known_hashes or _custom_media_hash_exists(folder, short_hash):
        state.skipped_dup += 1
        return
    dhash_val = await asyncio.to_thread(compute_dhash, sbytes) if ext not in (".gif", ".apng") else None
    if _is_duplicate_dhash(dhash_val, state.known_dhashes):
        state.skipped_dup += 1
        return
    os.makedirs(folder, exist_ok=True)
    emo = await asyncio.to_thread(classify_emotion_for_media_sync, sbytes, mime, f"{content} {st_name}")
    out_path = os.path.join(folder, f"{emo}_{short_hash}{ext}")
    await asyncio.to_thread(_write_binary_file_sync, out_path, sbytes)
    _record_media_hash(state, short_hash, dhash_val)
    state.added_emotions.append(emo)
    _log.info("%s", f"[MEDIA-CONTRIB] {sender} -> stickers/{os.path.basename(out_path)} ({emo})")


async def _ingest_gif_url(state: _MediaIngestState, g_url: str, content: str, sender: str,
                          emotions: dict, existing_gif_norms: set[str]) -> bool:
    """Bước 2a: một link GIF (Tenor/Giphy/URL). Trả True nếu emotion_media thay đổi."""
    norm_u = normalize_media_url(g_url)
    if not norm_u or norm_u in existing_gif_norms:
        state.skipped_dup += 1
        return False
    fetched = await fetch_gif_bytes_from_url(g_url)
    gbytes, gmime = fetched if fetched else (None, "image/gif")
    if gbytes:
        ghash = compute_sha256_short(gbytes)
        if ghash in state.known_hashes or _custom_media_hash_exists("", ghash):
            state.skipped_dup += 1
            return False
        state.known_hashes.add(ghash)
        state.idx.setdefault("sha256", []).append(ghash)
        state.idx_changed = True
    emo = await asyncio.to_thread(classify_emotion_for_media_sync, gbytes, gmime, f"{content} {g_url}")
    entry = emotions.setdefault(emo, {"keywords": [], "reactions": [], "inline_emojis": [], "gifs": [], "stickers": []})
    entry.setdefault("gifs", []).append(g_url)
    existing_gif_norms.add(norm_u)
    state.known_urls.add(norm_u)
    state.idx.setdefault("urls", []).append(norm_u)
    state.idx_changed = True
    state.added_emotions.append(emo)
    _log.info("%s", f"[MEDIA-CONTRIB] {sender} -> GIF URL ({emo}): {g_url}")
    return True


async def _ingest_custom_emoji(state: _MediaIngestState, em: str, m_cust, content: str, sender: str,
                               emotions: dict, existing_emoji_keys: set[str], guild_emoji_ids: set[str]) -> bool:
    """Bước 2b: một custom emoji <:name:id>. Trả True nếu emotion_media thay đổi."""
    is_anim = bool(m_cust.group(1))
    ename = m_cust.group(2)
    eid = m_cust.group(3)
    ekey = f"custom:{eid}"
    if ekey in existing_emoji_keys:
        state.skipped_dup += 1
        return False
    fetched = await fetch_custom_emoji_bytes(eid, animated=is_anim)
    ebytes, emime = fetched if fetched else (None, "image/png")
    emo = await asyncio.to_thread(classify_emotion_for_media_sync, ebytes, emime, f"{content} {ename}")
    if guild_emoji_ids and eid not in guild_emoji_ids:
        if ebytes:
            sh = compute_sha256_short(ebytes)
            cat = "gifs" if is_anim else "icons"
            ext = ".gif" if is_anim else ".png"
            s_folder = os.path.join(CUSTOM_MEDIA_DIR, cat)
            if sh in state.known_hashes or _custom_media_hash_exists(s_folder, sh):
                state.skipped_dup += 1
            else:
                os.makedirs(s_folder, exist_ok=True)
                await asyncio.to_thread(_write_binary_file_sync, os.path.join(s_folder, f"{emo}_{sh}{ext}"), ebytes)
                state.known_hashes.add(sh)
                state.idx.setdefault("sha256", []).append(sh)
                existing_emoji_keys.add(ekey)
                state.idx.setdefault("emojis", []).append(ekey)
                state.idx_changed = True
                state.added_emotions.append(emo)
                _log.info("%s", f"[MEDIA-CONTRIB] {sender} -> external emoji saved to {cat}/ ({emo}): {ename}")
        return False
    entry = emotions.setdefault(emo, {"keywords": [], "reactions": [], "inline_emojis": [], "gifs": [], "stickers": []})
    entry.setdefault("inline_emojis", []).append(em)
    entry.setdefault("reactions", []).append(em)
    existing_emoji_keys.add(ekey)
    state.idx.setdefault("emojis", []).append(ekey)
    state.idx_changed = True
    state.added_emotions.append(emo)
    return True


async def _ingest_plain_emoji(state: _MediaIngestState, em: str, content: str, sender: str,
                              emotions: dict, existing_emoji_keys: set[str]) -> bool:
    """Bước 2c: một emoji Unicode. Trả True nếu emotion_media thay đổi."""
    ekey = em.strip()
    if ekey in existing_emoji_keys:
        state.skipped_dup += 1
        return False
    emo = detect_emotion_from_text(em)
    if emo == "happy":
        emo = await asyncio.to_thread(classify_emotion_for_media_sync, None, "image/png", f"{content} {em}")
    entry = emotions.setdefault(emo, {"keywords": [], "reactions": [], "inline_emojis": [], "gifs": [], "stickers": []})
    inlines = entry.setdefault("inline_emojis", [])
    reacts = entry.setdefault("reactions", [])
    added_here = False
    if em not in inlines:
        inlines.append(em)
        added_here = True
    if em not in reacts:
        reacts.append(em)
        added_here = True
    if not added_here:
        state.skipped_dup += 1
        return False
    existing_emoji_keys.add(ekey)
    state.idx.setdefault("emojis", []).append(ekey)
    state.idx_changed = True
    state.added_emotions.append(emo)
    _log.info("%s", f"[MEDIA-CONTRIB] {sender} -> emoji {em} ({emo})")
    return True


async def _ingest_gif_and_emoji(state: _MediaIngestState, message, content: str, sender: str, att_urls: set[str]) -> None:
    """Bước 2: link GIF + emoji (Unicode & custom) ghi vào emotion_media.json."""
    gif_urls = [u for u in extract_gif_urls_from_message(message) if u not in att_urls]
    emojis = extract_emoji_info(content).get("emojis", [])
    if not gif_urls and not emojis:
        return

    em_data = get_emotion_media_data()
    emotions = em_data.setdefault("emotions", {})
    json_changed = False
    existing_gif_norms = set(state.known_urls)
    existing_emoji_keys = set(state.known_emojis)
    for entry in emotions.values():
        for g in (entry.get("gifs") or []):
            ng = normalize_media_url(str(g))
            if ng:
                existing_gif_norms.add(ng)
        for e_item in (entry.get("inline_emojis") or []):
            es = str(e_item).strip()
            m_e = _CUSTOM_EMOJI_FULL_RE.match(es)
            existing_emoji_keys.add(f"custom:{m_e.group(3)}" if m_e else es)

    for g_url in gif_urls:
        if await _ingest_gif_url(state, g_url, content, sender, emotions, existing_gif_norms):
            json_changed = True

    guild_emoji_ids = {str(ge.id) for ge in (getattr(getattr(message, "guild", None), "emojis", None) or [])}
    for em in emojis:
        m_cust = _CUSTOM_EMOJI_FULL_RE.match(em)
        if m_cust:
            if await _ingest_custom_emoji(state, em, m_cust, content, sender, emotions, existing_emoji_keys, guild_emoji_ids):
                json_changed = True
        elif await _ingest_plain_emoji(state, em, content, sender, emotions, existing_emoji_keys):
            json_changed = True

    if json_changed:
        await asyncio.to_thread(_write_emotion_media_atomic_sync, em_data)


async def _ack_media_message(message, state: _MediaIngestState) -> None:
    """Bước 3: thả reaction xác nhận (✅ / 👌 / emoji cảm xúc)."""
    if state.added_emotions:
        ack = EMOTION_ACK_REACTIONS.get(state.added_emotions[0])
        if ack:
            try:
                await message.add_reaction(ack)
            except DISCORD_ERRORS as _rx_exc:
                _log.info("%s", f'[CHANNEL-WARN] {_rx_exc}')
        try:
            await message.add_reaction("✅")
        except DISCORD_ERRORS as _ch_exc:
            _log.info("%s", f'[CHANNEL-WARN] {_ch_exc}')
    elif state.skipped_dup > 0:
        try:
            await message.add_reaction("👌")
        except DISCORD_ERRORS as _ch_exc:
            _log.info("%s", f'[CHANNEL-WARN] {_ch_exc}')


async def _handle_media_contribution(message, silent: bool = False):
    try:
        import aiohttp
    except ImportError:
        aiohttp = None  # type: ignore[assignment]

    content = (message.content or "").strip()
    sender = getattr(message.author, "display_name", None) or message.author.name
    att_urls = {getattr(a, "url", "") for a in (getattr(message, "attachments", []) or []) if getattr(a, "url", "")}
    images = await collect_image_attachments(message)

    async with _media_contrib_lock:
        idx = await asyncio.to_thread(_load_media_index_sync)
        state = _MediaIngestState(
            idx=idx,
            known_hashes=set(idx.get("sha256") or []),
            known_dhashes=list(idx.get("dhash") or []),
            known_urls=set(idx.get("urls") or []),
            known_emojis=set(idx.get("emojis") or []),
        )
        for img in images:
            await _ingest_one_attachment(state, img, content, sender)
        for st in (getattr(message, "stickers", None) or []):
            await _ingest_one_sticker(state, st, message, content, sender, aiohttp)
        await _ingest_gif_and_emoji(state, message, content, sender, att_urls)
        if state.idx_changed:
            await asyncio.to_thread(_save_media_index_atomic_sync, state.idx)

    if not silent:
        await _ack_media_message(message, state)


async def _handle_gossip_message(message):
    await _handle_media_contribution(message, silent=True)
    content = (message.content or "").strip()
    if not content or len(content) < 8 or content.startswith(("+", "/", "!", ".")):
        return
    sender = getattr(message.author, "display_name", None) or message.author.name
    roles_str = format_member_roles_str(get_member_roles(message.author))
    # Chỉ hóng chuyện ở kênh Chat chung (WATCH_CHANNEL_ID), không ghi từ Giải trí đường.
    if should_attempt_learning(content):
        _spawn_ch_task(learn_from_message_bg(sender, content, roles_str))




def _is_register_channel(channel) -> bool:
    if not channel:
        return False
    if REGISTER_CHANNEL_ID and getattr(channel, "id", 0) == REGISTER_CHANNEL_ID:
        return True
    cname = str(getattr(channel, "name", "") or "").lower()
    return ("nhập-môn-báo-danh" in cname) or ("nhap-mon-bao-danh" in cname)


def _parse_ingame_registration(content: str, discord_name: str) -> str:
    raw = (content or "").strip()
    if not raw or raw.startswith(("!", "/")) or re.match(r"^[sS](?:sync\w*|health|usage|channels|setuptable|kienthuc|hoso|vaitro)\b", raw):
        return ""
    if raw in (".", "。"):
        return re.sub(r"\s+", " ", (discord_name or "").strip())[:60]
    first_line = raw.splitlines()[0].strip()
    first_line = re.sub(r"^(?:tên\s*ingame|ingame|ign)\s*[:\-]?\s*", "", first_line, flags=re.IGNORECASE).strip()
    first_line = first_line.strip("`\"'“”").strip()
    if not first_line or len(first_line) > 60:
        return ""
    if re.fullmatch(r"[\W_]+", first_line):
        return ""
    return re.sub(r"\s+", " ", first_line)


async def _handle_register_message(message, is_edit: bool = False) -> None:
    discord_name = getattr(message.author, "display_name", None) or message.author.name
    ign = _parse_ingame_registration(message.content or "", discord_name)
    if not ign:
        return
    roles_str = format_member_roles_str(get_member_roles(message.author))
    status, old_ign, new_ign = await asyncio.to_thread(
        upsert_member_ingame, str(message.author.id), discord_name, ign, roles_str
    )
    if status == "invalid":
        return
    try:
        await message.add_reaction("🔄" if status == "updated" else "✅")
    except DISCORD_ERRORS as _re:
        _log.info("%s", f'[REGISTER] Không thể thả reaction báo danh: {_re}')
    try:
        dm_text = None
        if status == "updated":
            dm_text = f"🔄 Đã cập nhật tên ingame của bạn tại **{message.guild.name if message.guild else 'Linh Lung'}**: **{old_ign}** → **{new_ign}**!"
        elif status == "created":
            dm_text = f"✅ Đã xác nhận & ghi nhớ tên ingame của bạn tại **{message.guild.name if message.guild else 'Linh Lung'}** là **{new_ign}**!"
        elif is_edit:
            dm_text = f"✅ Tên ingame của bạn tại **{message.guild.name if message.guild else 'Linh Lung'}** giữ nguyên là **{new_ign}**."
        if dm_text:
            await message.author.send(dm_text)
    except DISCORD_ERRORS as _re:
        _log.info("%s", f'[REGISTER] Không gửi được DM xác nhận báo danh (có thể người dùng khóa DM): {_re}')


# ==============================================================================
# CÁC HANDLER MỞ RỘNG CHO HỆ THỐNG ĐA KÊNH V2
# ==============================================================================
_SECT_KEYWORDS = (
    "Huyền Cơ",
    "Cửu Linh",
    "Huyết Hà",
    "Thiết Y",
    "Tố Vấn",
    "Thần Tương",
    "Toái Mộng",
    "Long Ngâm",
    "Triều Quang",
    "Thương Lan",
)


def detect_sect_in_text(text: str) -> str:
    low = (text or "").lower()
    for sect in _SECT_KEYWORDS:
        if sect.lower() in low:
            return sect
    return ""


async def _handle_welcome_member(member, bot=None) -> bool:
    """Chào đón thành viên mới tại kênh Chào mừng và hướng dẫn lộ trình nhập môn."""
    from shared.config import (
        WELCOME_CHANNEL_ID,
        RULES_CHANNEL_ID,
        REGISTER_CHANNEL_ID,
        SECT_CHANNEL_ID,
        WATCH_CHANNEL_ID,
    )
    from services.discord_sender import send_webhook
    if not WELCOME_CHANNEL_ID or member is None:
        return False
    msg = (
        f"Chào mừng đạo hữu <@{member.id}> đã đặt chân tới **Nghênh Khách Đường** của **Linh Lung**! 🌸\n"
        f"Giữa ngàn mây ngọc bích, linh khí hội tụ — chúc đạo hữu có những giờ phút du ngoạn, luận kiếm và kết giao tri kỷ thật rực rỡ cùng các đồng môn.\n\n"
        f"✨ **Lộ trình nhập môn nhanh:**\n"
        f"1️⃣ **Đọc Môn Quy:** Ghé <#{RULES_CHANNEL_ID}> để nắm quy định và giữ gìn thanh danh tông môn.\n"
        f"2️⃣ **Báo danh in-game:** Sang <#{REGISTER_CHANNEL_ID}> gửi tên nhân vật **in-game** để hoàn tất báo danh.\n"
        f"3️⃣ **Chọn Lưu Phái:** Vào <#{SECT_CHANNEL_ID}> bấm nút chọn **1 trong 8 lưu phái** để tự động nhận vai trò.\n"
        f"4️⃣ **Giao lưu đồng môn:** Sau khi được <@&{ADMIN_LEADER_ROLE_IDS[0]}>, <@&{ADMIN_LEADER_ROLE_IDS[1]}> hoặc <@&{ADMIN_LEADER_ROLE_IDS[2]}> phê duyệt và mở khóa **Tiên Phủ Sinh Hoạt / Truyền Âm Đài**, mời ghé <#{WATCH_CHANNEL_ID}> thưởng trà, trò chuyện và luận đạo nhé!"
    )
    try:
        return await send_webhook("char_1", msg, mention_user_ids=[member.id], target_channel_id=WELCOME_CHANNEL_ID)
    except NET_ERRORS as e:
        _log.info("%s", f'[WELCOME] Lỗi gửi lời chào: {e}')
        return False


async def _handle_sect_message(message) -> str:
    """Ghi nhận môn phái thành viên tại kênh Lưu phái đường vào SQLite."""
    from shared.runtime_hooks import upsert_member_profile
    content = (message.content or "").strip()
    sender = getattr(message.author, "display_name", None) or message.author.name
    roles_str = format_member_roles_str(get_member_roles(message.author))
    sect = detect_sect_in_text(content)
    if sect:
        await asyncio.to_thread(
            upsert_member_profile,
            sender,
            str(message.author.id),
            roles_str,
            sect,
        )
        # Đã tắt thả icon ngoài kênh sticker AI & khai báo tên ingame.
    elif should_attempt_learning(content):
        _spawn_ch_task(learn_from_message_bg(sender, content, roles_str))
    return sect


async def _handle_rules_or_announcement(message, channel_kind: str = "announcement") -> bool:
    """Tự động ghim nội quy/thông báo chính thức vào SQLite (pinned=1), giữ yên lặng trên kênh."""
    from shared.runtime_hooks import upsert_knowledge_item
    from services.utils import has_admin_sync_permission
    content = (message.content or "").strip()
    if len(content) < 12 or not has_admin_sync_permission(message.author):
        return False
    sender = getattr(message.author, "display_name", None) or message.author.name
    category = "noi_quy" if channel_kind == "rules" else "thong_bao"
    subj = "Nội quy bang hội" if channel_kind == "rules" else "Thông báo bang hội"
    try:
        await asyncio.to_thread(
            upsert_knowledge_item,
            category=category,
            subject=subj,
            fact=content[:500],
            source=f"{channel_kind}:{sender}",
            pinned=True,
            score=5,
        )
        # Đã tắt thả icon ngoài kênh sticker AI & khai báo tên ingame.
        return True
    except DB_IO_ERRORS as e:
        _log.info("%s", f'[PIN-CHANNEL] Lỗi lưu {channel_kind}: {e}')
        return False
