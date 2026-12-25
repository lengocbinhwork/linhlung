from shared.logger_setup import get_logger
from shared.errors import DISCORD_ERRORS, NET_ERRORS
_log = get_logger("discord_sender")

import asyncio
import json
import os
import random
import time

try:
    import aiohttp
except ImportError:
    aiohttp = None

try:
    import discord
except ImportError:
    discord = None

from shared.config import (
    BOT_LOG_CHANNEL_ID,
    CUSTOM_MEDIA_DIR,
    AI_TEAM_CHANNEL_ID,
    WATCH_CHANNEL_ID,
    get_characters_config,
    get_emotion_media_data,
)
from services.utils import (
    detect_emotion_from_text,
    extract_emoji_info,
)

webhook_lock = asyncio.Lock()
LAST_AI_SPOKE_TS = 0.0
_DEAD_WEBHOOK_UNTIL: dict[str, float] = {}
last_spoken_char_key: str | None = None
last_webhook_sent_ts: float = 0.0
MIN_WEBHOOK_GAP_SEC: float = 8.0
last_emotion_media_ts: float = 0.0
_BOT_CLIENTS: dict[str, object] = {}


def register_bot_client(char_key: str, bot_client: object) -> None:
    if bot_client is not None:
        _BOT_CLIENTS[char_key] = bot_client


def get_bot_client(char_key: str):
    return _BOT_CLIENTS.get(char_key)

def get_last_ai_spoke_ts() -> float:
    return LAST_AI_SPOKE_TS


def get_last_spoken_char_key() -> str | None:
    return last_spoken_char_key


def set_last_spoken_char_key(char_key: str | None) -> None:
    global last_spoken_char_key
    last_spoken_char_key = char_key


async def send_webhook(
    char_key: str,
    content: str,
    mention_user_ids: list[int] | None = None,
    mention_role_ids: list[int] | None = None,
    attachment_path: str | None = None,
    target_channel_id: int | None = None,
) -> bool:
    global LAST_AI_SPOKE_TS, last_webhook_sent_ts, last_spoken_char_key
    if not content:
        return False
    chars = get_characters_config()["characters"]
    char = chars[char_key]
    webhook_url = char.get("webhook", "")
    allowed = {"parse": []}
    if mention_user_ids:
        allowed["users"] = [str(uid) for uid in dict.fromkeys(mention_user_ids)]
    if mention_role_ids:
        allowed["roles"] = [str(rid) for rid in dict.fromkeys(mention_role_ids)]

    async with webhook_lock:
        now_m = asyncio.get_running_loop().time()
        wait_gap = MIN_WEBHOOK_GAP_SEC - (now_m - last_webhook_sent_ts)
        if wait_gap > 0:
            await asyncio.sleep(min(wait_gap, 12.0))
        last_webhook_sent_ts = asyncio.get_running_loop().time()

    chunks: list[str] = []
    if len(content) <= 1900:
        chunks = [content]
    else:
        cur = ""
        for ln in content.splitlines():
            cand = f"{cur}\n{ln}".strip() if cur else ln
            if len(cand) <= 1880:
                cur = cand
            else:
                if cur:
                    chunks.append(cur)
                while len(ln) > 1880:
                    chunks.append(ln[:1880])
                    ln = ln[1880:]
                cur = ln
        if cur:
            chunks.append(cur)

    bot_cli = get_bot_client(char_key)
    dest_channel_id = int(target_channel_id or AI_TEAM_CHANNEL_ID or WATCH_CHANNEL_ID or 0)
    if bot_cli is not None and discord is not None and dest_channel_id and getattr(bot_cli, "is_ready", lambda: False)():
        try:
            ch = bot_cli.get_channel(dest_channel_id)
            if ch is None:
                ch = await bot_cli.fetch_channel(dest_channel_id)
            if ch is not None:
                am_first = discord.AllowedMentions(
                    users=[discord.Object(id=int(u)) for u in dict.fromkeys(mention_user_ids)] if mention_user_ids else False,
                    roles=[discord.Object(id=int(r)) for r in dict.fromkeys(mention_role_ids)] if mention_role_ids else False,
                    everyone=False,
                )
                sent_via_bot = False
                for idx, ch_txt in enumerate(chunks):
                    use_file = (
                        idx + 1 == len(chunks)
                        and attachment_path
                        and os.path.isfile(attachment_path)
                    )
                    kwargs = {
                        "content": ch_txt[:1900],
                        "allowed_mentions": am_first if idx == 0 else discord.AllowedMentions.none(),
                    }
                    if use_file:
                        kwargs["file"] = discord.File(attachment_path)
                    await ch.send(**kwargs)
                    LAST_AI_SPOKE_TS = time.time()
                    last_spoken_char_key = char_key
                    sent_via_bot = True
                    if idx + 1 < len(chunks):
                        await asyncio.sleep(1.0)
                if sent_via_bot:
                    return True
        # Gồm cả lỗi Discord (Forbidden/NotFound/HTTPException): mất quyền gửi
        # hoặc kênh bị xóa vẫn phải rơi xuống nhánh webhook như hành vi gốc.
        except NET_ERRORS + DISCORD_ERRORS as be:
            err_msg = f"[BOT-SEND] Lỗi gửi trực tiếp qua bot {char['name']} (channel={dest_channel_id}), fallback sang webhook: {be}"
            _log.info("%s", err_msg)
            if dest_channel_id != BOT_LOG_CHANNEL_ID:
                await send_bot_log_throttled(f"bot_send_{char_key}_{dest_channel_id}", f"⚠️ {err_msg}", cooldown_sec=60.0, char_key=char_key)

    if _DEAD_WEBHOOK_UNTIL.get(webhook_url, 0.0) > time.time():
        return False
    if aiohttp is None or not webhook_url or webhook_url.startswith("YOUR_"):
        warn_msg = f"[WEBHOOK] Bỏ qua fallback cho {char['name']} (channel={dest_channel_id}): chưa cấu hình webhook URL hợp lệ hoặc thiếu aiohttp."
        _log.info("%s", warn_msg)
        if dest_channel_id != BOT_LOG_CHANNEL_ID:
            await send_bot_log_throttled(f"webhook_missing_{char_key}_{dest_channel_id}", f"⚠️ {warn_msg}", cooldown_sec=60.0, char_key=char_key)
        return False

    try:
        sent_any = False
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            for idx, ch_txt in enumerate(chunks):
                payload = {
                    "username": char["name"],
                    "content": ch_txt[:1900],
                    "allowed_mentions": allowed if idx == 0 else {"parse": []},
                }
                use_file = (
                    idx + 1 == len(chunks)
                    and attachment_path
                    and os.path.isfile(attachment_path)
                )
                if use_file:
                    form = aiohttp.FormData()
                    form.add_field("payload_json", json.dumps(payload, ensure_ascii=False), content_type="application/json")
                    def _read_att_sync(p: str) -> bytes:
                        with open(p, "rb") as af:
                            return af.read()
                    file_bytes = await asyncio.to_thread(_read_att_sync, attachment_path)
                    form.add_field("file", file_bytes, filename=os.path.basename(attachment_path))
                    req_ctx = session.post(webhook_url, data=form)
                else:
                    req_ctx = session.post(webhook_url, json=payload)
                async with req_ctx as resp:
                    if resp.status in (200, 204):
                        LAST_AI_SPOKE_TS = time.time()
                        last_spoken_char_key = char_key
                        sent_any = True
                    else:
                        wh_err = f"[WEBHOOK] Lỗi gửi {char['name']} (HTTP {resp.status}, channel={dest_channel_id}): {await resp.text()}"
                        if resp.status == 404 and "10015" in wh_err:
                            _DEAD_WEBHOOK_UNTIL[webhook_url] = time.time() + 3600.0
                        _log.info("%s", wh_err)
                        if dest_channel_id != BOT_LOG_CHANNEL_ID:
                            await send_bot_log_throttled(f"wh_http_{char_key}_{dest_channel_id}", f"⚠️ {wh_err[:400]}", cooldown_sec=60.0, char_key=char_key)
                        return sent_any
                if idx + 1 < len(chunks):
                    await asyncio.sleep(1.0)
        return sent_any
    except NET_ERRORS as e:
        wh_exc_msg = f"[WEBHOOK] Ngoại lệ gửi {char['name']} (channel={dest_channel_id}): {e}"
        _log.info("%s", wh_exc_msg)
        if dest_channel_id != BOT_LOG_CHANNEL_ID:
            await send_bot_log_throttled(f"wh_exc_{char_key}_{dest_channel_id}", f"⚠️ {wh_exc_msg}", cooldown_sec=60.0, char_key=char_key)
        return False


def _resolve_custom_media_pool(kind: str, emotion: str, configured_items: list) -> list[str]:
    pool: list[str] = []
    for item in configured_items or []:
        val = str(item or "").strip()
        if not val:
            continue
        if val.startswith(("http://", "https://")):
            pool.append(val)
        else:
            cand = val if os.path.isabs(val) else os.path.join(CUSTOM_MEDIA_DIR, kind, val)
            if os.path.isfile(cand):
                pool.append(cand)
    subfolders = [kind] + (["memes", "icons"] if kind == "stickers" else [])
    exts = (".gif", ".png", ".apng", ".webp", ".jpg", ".jpeg")
    for sub in subfolders:
        folder = os.path.join(CUSTOM_MEDIA_DIR, sub)
        if os.path.isdir(folder):
            for fn in sorted(os.listdir(folder)):
                if fn.lower().endswith(exts) and (fn.lower().startswith(emotion.lower()) or fn.lower().startswith("all_")):
                    full = os.path.join(folder, fn)
                    if full not in pool:
                        pool.append(full)
    return pool


def _apply_emotion_effects(char_key: str, reply_text: str, is_guide: bool = False) -> tuple[str, str | None]:
    global last_emotion_media_ts
    if is_guide or not reply_text or "http" in reply_text.lower():
        return reply_text, None

    cfg = get_emotion_media_data()
    settings = cfg.get("settings") or {}
    emotions = cfg.get("emotions") or {}
    emo = detect_emotion_from_text(reply_text, char_key=char_key)
    emo_entry = emotions.get(emo) or {}

    out_text = reply_text
    if settings.get("enable_inline_emoji", True) and not extract_emoji_info(out_text).get("has_emoji"):
        inline_pool = [str(e).strip() for e in (emo_entry.get("inline_emojis") or []) if str(e).strip()]
        chance = float(settings.get("inline_emoji_chance", 0.22))
        if inline_pool and random.random() < chance:
            out_text = f"{out_text} {random.choice(inline_pool)}".strip()

    now_t = time.time()
    cooldown = float(settings.get("media_cooldown_sec", 45))
    attachment_path: str | None = None
    if (now_t - last_emotion_media_ts) >= cooldown:
        sticker_pool = _resolve_custom_media_pool("stickers", emo, emo_entry.get("stickers") or []) if settings.get("enable_sticker", True) else []
        gif_pool = _resolve_custom_media_pool("gifs", emo, emo_entry.get("gifs") or []) if settings.get("enable_gif", True) else []

        picked: str | None = None
        if sticker_pool and random.random() < float(settings.get("sticker_chance", 0.12)):
            picked = random.choice(sticker_pool)
        elif gif_pool and random.random() < float(settings.get("gif_chance", 0.12)):
            picked = random.choice(gif_pool)

        if picked:
            last_emotion_media_ts = now_t
            if picked.startswith(("http://", "https://")):
                out_text = f"{out_text}\n{picked}".strip()
            else:
                attachment_path = picked

    return out_text, attachment_path


_BOT_LOG_COOLDOWN: dict[str, float] = {}


async def send_bot_log_throttled(key: str, text: str, cooldown_sec: float = 60.0, char_key: str = "char_1") -> bool:
    """Gửi log về kênh Nhật Ký bot có giới hạn cooldown để tránh spam khi lỗi lặp."""
    now_m = time.monotonic()
    last_ts = _BOT_LOG_COOLDOWN.get(key, 0.0)
    if last_ts and (now_m - last_ts) < max(0.0, float(cooldown_sec)):
        return False
    _BOT_LOG_COOLDOWN[key] = now_m
    if len(_BOT_LOG_COOLDOWN) > 200:
        cutoff = now_m - 3600.0
        for k in [k for k, ts in _BOT_LOG_COOLDOWN.items() if ts < cutoff]:
            _BOT_LOG_COOLDOWN.pop(k, None)
    return await send_bot_log(text, char_key=char_key)


async def send_bot_log(text: str, char_key: str = "char_1") -> bool:
    """Gửi log hệ thống về kênh Nhật Ký bot (thử lần lượt các bot sẵn sàng nếu thiếu quyền)."""
    if not text:
        return False
    if not BOT_LOG_CHANNEL_ID:
        _log.info("%s", '[BOT-LOG] Bỏ qua gửi log: BOT_LOG_CHANNEL_ID chưa được cấu hình (=0).')
        return False
    if discord is None:
        return False
    candidates = []
    for k in (char_key, "char_1", "char_2", "cmd_bot"):
        if k and k not in candidates:
            candidates.append(k)
    last_err = None
    for k in candidates:
        bot_cli = get_bot_client(k)
        if bot_cli is None or not getattr(bot_cli, "is_ready", lambda: False)():
            continue
        try:
            ch = bot_cli.get_channel(BOT_LOG_CHANNEL_ID)
            if ch is None:
                ch = await bot_cli.fetch_channel(BOT_LOG_CHANNEL_ID)
            if ch is None:
                continue
            await ch.send(content=text[:1900], allowed_mentions=discord.AllowedMentions.none())
            return True
        except DISCORD_ERRORS as e:
            last_err = f"{k}: {e}"
            continue
    if last_err:
        _log.info("%s", f'[BOT-LOG] Không gửi được log lên kênh Nhật Ký bot: {last_err}')
    return False
