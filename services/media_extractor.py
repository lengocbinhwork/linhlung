from shared.logger_setup import get_logger
_log = get_logger("media_extractor")

import asyncio
import html
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlparse

try:
    import aiohttp
except ImportError:
    aiohttp = None

try:
    from google.genai import types
except ImportError:
    types = None

from shared.errors import DISCORD_ERRORS, NET_ERRORS
from shared.config import (
    FALLBACK_MODELS,
    LINK_FETCH_TIMEOUT_SEC,
    MAX_IMAGE_BYTES,
    MAX_IMAGES_PER_MESSAGE,
    MAX_LINK_RAW_BYTES,
    MAX_LINK_TEXT_CHARS,
    MAX_LINKS_PER_MESSAGE,
    get_cached_gemini_clients,
)

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
URL_REGEX = re.compile(r"https?://[^\s<>()\"']+", re.IGNORECASE)


def _detect_image_mime(raw_bytes: bytes, filename: str = "", content_type: str = "") -> str:
    """Xác định chính xác MIME type từ magic bytes (ưu tiên), sau đó đến content_type/đuôi file."""
    if not raw_bytes or len(raw_bytes) < 8:
        return ""
    head = raw_bytes[:16]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith(b"BM"):
        return "image/bmp"
    ctype = (content_type or "").split(";")[0].strip().lower()
    if ctype in ("image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif", "image/heic", "image/heif"):
        return "image/jpeg" if ctype == "image/jpg" else ctype
    low_fn = (filename or "").lower()
    if low_fn.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if low_fn.endswith(".png"):
        return "image/png"
    if low_fn.endswith(".webp"):
        return "image/webp"
    if low_fn.endswith(".gif"):
        return "image/gif"
    if low_fn.endswith(".heic"):
        return "image/heic"
    if low_fn.endswith(".heif"):
        return "image/heif"
    return ""


async def collect_image_attachments(message) -> list[dict]:
    images: list[dict] = []
    for att in getattr(message, "attachments", []) or []:
        if len(images) >= MAX_IMAGES_PER_MESSAGE:
            break
        ctype = (getattr(att, "content_type", "") or "").lower()
        fname = (getattr(att, "filename", "") or "image.png").strip()
        is_image = ctype.startswith("image/") or fname.lower().endswith(IMAGE_EXTENSIONS)
        if not is_image:
            continue
        size = getattr(att, "size", 0) or 0
        if size > MAX_IMAGE_BYTES:
            continue
        try:
            raw_bytes = await att.read()
            if not raw_bytes or len(raw_bytes) > MAX_IMAGE_BYTES:
                continue
            mime = _detect_image_mime(raw_bytes, fname, ctype)
            if not mime:
                _log.info("%s", f'[MEDIA-IMG] Bỏ qua ảnh {fname}: định dạng không được hỗ trợ hoặc tệp rỗng.')
                continue
            images.append({"filename": fname, "mime_type": mime, "bytes": raw_bytes})
        # `Attachment.read()` ném lỗi Discord (CDN hết hạn -> NotFound/Forbidden):
        # bỏ qua đúng ảnh lỗi rồi xử lý tiếp phần còn lại của tin nhắn.
        except NET_ERRORS + DISCORD_ERRORS as e:
            _log.info("%s", f'[MEDIA-IMG] Không tải được ảnh {fname}: {e}')
    return images


def _html_to_clean_text(raw_html: str) -> tuple[str, str]:
    title_match = re.search(r"<title[^>]*>(.*?)</title>", raw_html, flags=re.IGNORECASE | re.DOTALL)
    title = html.unescape(re.sub(r"\s+", " ", title_match.group(1))).strip() if title_match else ""
    cleaned = re.sub(
        r"<(script|style|noscript|svg|nav|footer|header|aside)[^>]*>.*?</\1>",
        " ",
        raw_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    cleaned = re.sub(r"<!--.*?-->", " ", cleaned, flags=re.DOTALL)
    cleaned = re.sub(r"<(br|p|div|li|tr|h[1-6]|section|article)[^>]*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in cleaned.splitlines()]
    lines = [ln for ln in lines if ln]
    text = "\n".join(lines)[:MAX_LINK_TEXT_CHARS]
    return title, text


async def _fetch_single_url_content(session, url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    if parsed.path.lower().endswith(IMAGE_EXTENSIONS):
        return ""
    cur_url = url
    try:
        for _hop in range(5):
            if not await _is_safe_public_url_async(cur_url):
                return f"- Link ({url}): Bị chặn vì trỏ tới địa chỉ nội bộ hoặc không an toàn."
            async with session.get(
                cur_url,
                allow_redirects=False,
                headers={"User-Agent": "Mozilla/5.0 (compatible; LinhLungBot/1.0)"},
            ) as resp:
                if resp.status in (301, 302, 303, 307, 308):
                    loc = resp.headers.get("Location")
                    if not loc:
                        return ""
                    cur_url = urljoin(cur_url, loc)
                    continue
                if resp.status >= 400:
                    return f"- Link ({url}): Không truy cập được (HTTP {resp.status})."
                ctype = (resp.headers.get("Content-Type", "") or "").lower()
                if not any(t in ctype for t in ("text/html", "text/plain", "application/json", "application/xml")):
                    return f"- Link ({url}): Định dạng tệp `{ctype or 'không rõ'}`, không phải trang văn bản."
                raw_bytes = await resp.content.read(MAX_LINK_RAW_BYTES)
                charset = resp.charset or "utf-8"
                decoded = raw_bytes.decode(charset, errors="replace")
                if "text/html" in ctype:
                    title, text = _html_to_clean_text(decoded)
                    if not text:
                        return f"- Link ({url}): Trang trống hoặc chặn đọc tự động."
                    header = f"Tiêu đề: {title} | " if title else ""
                    return f"- Link ({url}) [{header}Nội dung trích xuất]:\n{text}"
                plain = re.sub(r"\s+", " ", decoded).strip()[:MAX_LINK_TEXT_CHARS]
                return f"- Link ({url}) [Nội dung văn bản]:\n{plain}" if plain else ""
        return f"- Link ({url}): Quá nhiều chuyển hướng (redirect)."
    # Gồm LookupError khi trang khai báo charset lạ (bytes.decode).
    except NET_ERRORS + (LookupError,) as e:
        return f"- Link ({url}): Không đọc được nội dung ({type(e).__name__})."



def _is_public_ip(ip_obj) -> bool:
    return not (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


def _is_safe_public_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        host = parsed.hostname.strip().lower()
        if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host.endswith(".local"):
            return False
        try:
            return _is_public_ip(ipaddress.ip_address(host))
        except ValueError:
            _log.debug("Host %s không phải IP literal, chuyển sang kiểm tra DNS", host)
        # Phân giải DNS và kiểm tra tất cả IP trả về để chặn SSRF/DNS trỏ nội bộ
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        if not infos:
            return False
        for info in infos:
            ip_str = info[4][0]
            try:
                if not _is_public_ip(ipaddress.ip_address(ip_str)):
                    return False
            except ValueError:
                return False
        return True
    except (OSError, ValueError):
        return False


async def _is_safe_public_url_async(url: str) -> bool:
    return await asyncio.to_thread(_is_safe_public_url, url)



def _make_safe_connector():
    """Tạo aiohttp.TCPConnector có resolver pin IP công khai, chống DNS rebinding (TOCTOU)."""
    if aiohttp is None:
        return None
    from aiohttp.abc import AbstractResolver

    class _SafePublicResolver(AbstractResolver):
        async def resolve(self, host: str, port: int = 0, family: int = socket.AF_INET):
            loop = asyncio.get_running_loop()
            infos = await loop.getaddrinfo(host, port, family=family, type=socket.SOCK_STREAM)
            if not infos:
                raise OSError(f"Không phân giải được DNS cho host: {host}")
            results = []
            for fam, _typ, proto, _canon, sockaddr in infos:
                ip_str = sockaddr[0]
                if not _is_public_ip(ipaddress.ip_address(ip_str)):
                    raise OSError(f"Từ chối IP nội bộ/không công khai (SSRF guard): {ip_str}")
                results.append({
                    "hostname": host,
                    "host": ip_str,
                    "port": port,
                    "family": fam,
                    "proto": proto,
                    "flags": socket.AI_NUMERICHOST,
                })
            return results

        async def close(self) -> None:
            return None

    return aiohttp.TCPConnector(resolver=_SafePublicResolver())


async def extract_links_context(text: str) -> str:
    if aiohttp is None:
        return ""
    raw_urls = URL_REGEX.findall(text or "")
    if not raw_urls:
        return ""
    unique_urls: list[str] = []
    for u in raw_urls:
        clean_u = u.rstrip(".,;:!?)]}")
        if clean_u and await _is_safe_public_url_async(clean_u) and clean_u not in unique_urls:
            unique_urls.append(clean_u)
        if len(unique_urls) >= MAX_LINKS_PER_MESSAGE:
            break
    if not unique_urls:
        return ""
    timeout = aiohttp.ClientTimeout(total=LINK_FETCH_TIMEOUT_SEC)
    async with aiohttp.ClientSession(timeout=timeout, connector=_make_safe_connector()) as session:
        tasks = [_fetch_single_url_content(session, u) for u in unique_urls]
        results = await asyncio.gather(*tasks, return_exceptions=True)
    blocks = []
    for r in results:
        if isinstance(r, Exception):
            _log.info("[MEDIA-LINK] Bỏ qua 1 liên kết lỗi: %s", r)
        elif r:
            blocks.append(r)
    return "\n\n".join(blocks)


def _is_gif_like_url(url: str) -> bool:
    low_u = (url or "").lower()
    return any(k in low_u for k in (".gif", "tenor.com", "giphy.com", "klipy.com", ".mp4", ".webm"))


def extract_gif_urls_from_message(message) -> list[str]:
    urls: list[str] = []
    txt = getattr(message, "content", "") or ""
    for part in txt.replace("\n", " ").split():
        clean_u = part.strip("<>()\"'].,;!?")
        if clean_u.startswith(("http://", "https://")) and _is_gif_like_url(clean_u):
            if clean_u not in urls:
                urls.append(clean_u)
    for emb in getattr(message, "embeds", []) or []:
        for attr in ("url",):
            val = getattr(emb, attr, None)
            if isinstance(val, str) and _is_gif_like_url(val) and val not in urls:
                urls.append(val)
        for sub_attr in ("video", "image", "thumbnail"):
            sub_obj = getattr(emb, sub_attr, None)
            surl = getattr(sub_obj, "url", None) if sub_obj else None
            if isinstance(surl, str) and _is_gif_like_url(surl) and surl not in urls:
                urls.append(surl)
    for att in getattr(message, "attachments", []) or []:
        ctype = (getattr(att, "content_type", "") or "").lower()
        fname = (getattr(att, "filename", "") or "").lower()
        aurl = getattr(att, "url", None)
        if ("gif" in ctype or fname.endswith(".gif")) and isinstance(aurl, str) and aurl not in urls:
            urls.append(aurl)
    return urls[:3]


async def _read_bounded_bytes(resp, max_bytes: int) -> bytes | None:
    cl = resp.headers.get("Content-Length")
    if cl is not None:
        try:
            if int(cl) > max_bytes:
                return None
        except ValueError:
            _log.debug("Content-Length không hợp lệ (%r), bỏ qua kiểm tra trước", cl)
    chunks: list[bytes] = []
    total = 0
    async for chunk in resp.content.iter_chunked(65536):
        total += len(chunk)
        if total > max_bytes:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


async def fetch_sticker_and_gif_bytes(message, existing_images: list[dict], gif_urls: list[str]) -> list[dict]:
    if aiohttp is None:
        return list(existing_images)
    out = list(existing_images)
    sticker_items = getattr(message, "stickers", None) or []
    for st in sticker_items:
        if len(out) >= MAX_IMAGES_PER_MESSAGE:
            break
        st_url = getattr(st, "url", None)
        if isinstance(st_url, str) and st_url.startswith(("http://", "https://")) and await _is_safe_public_url_async(st_url):
            if not any(x.get("filename", "").startswith("sticker_") for x in out):
                try:
                    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as sess:
                        async with sess.get(st_url, allow_redirects=False) as resp:
                            if resp.status == 200:
                                sbytes = await _read_bounded_bytes(resp, MAX_IMAGE_BYTES)
                                if sbytes:
                                    sctype = (resp.headers.get("Content-Type", "") or "").lower()
                                    smime = _detect_image_mime(sbytes, st_url, sctype)
                                    if not smime:
                                        continue
                                    sext = smime.split("/", 1)[-1].replace("jpeg", "jpg")
                                    out.append(
                                        {
                                            "filename": f"sticker_{getattr(st, 'id', 'item')}.{sext}",
                                            "mime_type": smime,
                                            "bytes": sbytes,
                                        }
                                    )
                except NET_ERRORS as st_exc:
                    _log.info("%s", f'[MEDIA-STICKER] Bỏ qua sticker lỗi: {st_exc}')
    if gif_urls and not out:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as gsess:
                for idx, g_url in enumerate(gif_urls[:2]):
                    if not await _is_safe_public_url_async(g_url):
                        continue
                    async with gsess.get(g_url, allow_redirects=False) as gresp:
                        if gresp.status == 200:
                            gbytes = await _read_bounded_bytes(gresp, MAX_IMAGE_BYTES)
                            if gbytes:
                                gctype = (gresp.headers.get("Content-Type", "") or "").lower()
                                gmime = _detect_image_mime(gbytes, g_url, gctype)
                                if not gmime:
                                    continue
                                gext = gmime.split("/", 1)[-1].replace("jpeg", "jpg")
                                out.append({"filename": f"gif_{idx+1}.{gext}", "mime_type": gmime, "bytes": gbytes})
        except NET_ERRORS as gf_exc:
            _log.info("%s", f'[MEDIA-GIF] Bỏ qua GIF lỗi: {gf_exc}')
    return out


def describe_images_with_gemini_sync(images: list[dict], user_caption: str = "") -> str:
    clients = get_cached_gemini_clients()
    if not clients or types is None or not images:
        return ""
    prompt = (
        "Hãy phân tích kỹ cả biểu cảm, hành động, khung cảnh và sắc thái tự nhiên (không dùng từ kỹ thuật như GIF, icon, emoji) trong các hình ảnh đính kèm:\n"
        "- Nếu là ảnh biểu cảm/meme/nhân vật: nêu rõ biểu cảm khuôn mặt, hành động/tư thế, sắc thái cảm xúc và ý nghĩa biểu cảm đó.\n"
        "- Nếu có chữ, bảng biểu, thông số, tọa độ, lịch sự kiện hoặc tài liệu game: trích xuất chính xác, súc tích.\n"
        "Trình bày ngắn gọn, rõ ý bằng tiếng Việt."
    )
    if user_caption:
        prompt += f"\nLời nhắn kèm theo của người gửi: \"{user_caption}\""

    parts: list = [prompt]
    for img in images:
        parts.append(types.Part.from_bytes(data=img["bytes"], mime_type=img["mime_type"]))

    for _k_idx, _k_tot, vision_client in clients:
        for model_name in FALLBACK_MODELS:
            try:
                resp = vision_client.models.generate_content(
                    model=model_name,
                    contents=parts,
                    config=types.GenerateContentConfig(temperature=0.2, max_output_tokens=450),
                )
                extracted = (getattr(resp, "text", None) or "").strip()
                if extracted:
                    return extracted
            except Exception as e:
                err_s = repr(e)
                _log.info("%s", f'[MEDIA-IMG] Key#{_k_idx}/{_k_tot} lỗi {model_name}: {err_s[:120]}')
                err_up = err_s.upper()
                if "INVALID_ARGUMENT" in err_up or "UNABLE TO PROCESS INPUT IMAGE" in err_up or re.search(r"\b400\b", err_up):
                    _log.info("%s", '[MEDIA-IMG] Dừng thử lại: lỗi 400 INVALID_ARGUMENT từ ảnh đầu vào (không phải lỗi API key).')
                    return ""
                if "429" in err_s or "RESOURCE_EXHAUSTED" in err_up:
                    break
                continue
    return ""

VALID_EMOTIONS = ("happy", "tease", "angry", "sad", "shock", "love", "greet", "study")
EMOTION_ACK_REACTIONS = {
    "happy": "😆",
    "tease": "😏",
    "angry": "💢",
    "sad": "🥺",
    "shock": "😱",
    "love": "❤️",
    "greet": "👋",
    "study": "🧐",
}
_EMOTION_ALIASES = {
    "happy": ("happy", "vui", "haha", "hihi", "cuoi", "cười", "lol", "lmao", "fun"),
    "tease": ("tease", "treu", "trêu", "ca khia", "cà khịa", "smirk", "troll", "choc", "chọc"),
    "angry": ("angry", "gian", "giận", "tuc", "tức", "buc", "bực", "rage", "mad", "bonk"),
    "sad": ("sad", "buon", "buồn", "khoc", "khóc", "cry", "sob", "met", "mệt", "rip"),
    "shock": ("shock", "soc", "sốc", "ngac nhien", "ngạc nhiên", "wow", "omg", "wtf", "surprised"),
    "love": ("love", "yeu", "yêu", "thuong", "thương", "tim", "heart", "hug", "om", "ôm", "kiss", "uwu"),
    "greet": ("greet", "chao", "chào", "hello", "hi", "bye", "tam biet", "tạm biệt", "wave", "morning", "ngu ngon"),
    "study": ("study", "cham chu", "chăm chú", "hoc hoi", "học hỏi", "ghi chep", "ghi chép", "doc sach", "đọc sách", "nghien cuu", "nghiên cứu", "suy ngam", "suy ngẫm", "tap trung", "tập trung", "note", "think"),
}


def _guess_emotion_from_text_hint(text_hint: str) -> str | None:
    low = (text_hint or "").lower()
    if not low:
        return None
    for emo, aliases in _EMOTION_ALIASES.items():
        for a in aliases:
            if re.search(rf"(?<!\w){re.escape(a)}(?!\w)", low):
                return emo
    return None


def classify_emotion_for_media_sync(
    image_bytes: bytes | None = None,
    mime_type: str = "image/png",
    text_hint: str = "",
) -> str:
    explicit = _guess_emotion_from_text_hint(text_hint)
    if explicit and not image_bytes:
        return explicit

    clients = get_cached_gemini_clients()
    if image_bytes and clients and types is not None:
        prompt = (
            "Phan loai bieu cam cua hinh anh/sticker/GIF/emoji nay vao DUNG 1 trong 7 nhan sau: "
            "happy, tease, angry, sad, shock, love, greet, study.\n"
            "- happy: vui ve, cuoi tuoi, an mung, thich thu\n"
            "- tease: ca khia, cuoi deu, liem mep, choc gheo, tinh quai\n"
            "- angry: tuc gian, quat mang, danh, cam kiem, ham doa\n"
            "- sad: buon ba, khoc, met moi, that vong, xin loi\n"
            "- shock: ngac nhien, bat ngo, hoang hot, ngo ngac\n"
            "- love: yeu thuong, tha tim, om ap, ngai ngung, de thuong\n"
            "- greet: chao hoi, vay tay, chuc ngu ngon, tam biet\n"
            "- study: cham chu, hoc hoi, doc sach, ghi chep, suy ngam, tim hieu\n"
            "Chi tra ve DUY NHAT 1 tu tieng Anh trong danh sach tren, khong giai thich."
        )
        if text_hint:
            prompt += f"\nGoi y ten/chu thich: {text_hint[:120]}"
        parts: list = [prompt, types.Part.from_bytes(data=image_bytes, mime_type=mime_type or "image/png")]
        for _k_idx, _k_tot, vision_client in clients[:min(4, len(clients))]:
            for model_name in FALLBACK_MODELS:
                try:
                    resp = vision_client.models.generate_content(
                        model=model_name,
                        contents=parts,
                        config=types.GenerateContentConfig(temperature=0.1, max_output_tokens=16),
                    )
                    raw = (getattr(resp, "text", None) or "").strip().lower()
                    for emo in VALID_EMOTIONS:
                        if re.search(rf"\b{emo}\b", raw):
                            return emo
                except Exception as e:
                    if "429" in repr(e) or "RESOURCE_EXHAUSTED" in repr(e):
                        break
                    continue

    return explicit or "happy"


async def fetch_url_bytes_async(
    url: str,
    max_bytes: int = 8 * 1024 * 1024,
    timeout_sec: float = 12.0,
    max_redirects: int = 5,
) -> tuple[bytes, str] | None:
    if not url or not url.startswith(("http://", "https://")) or not await _is_safe_public_url_async(url):
        return None
    from urllib.parse import urljoin
    headers = {"User-Agent": "Mozilla/5.0 (compatible; LinhLungBot/1.0)"}
    if aiohttp is not None:
        try:
            timeout = aiohttp.ClientTimeout(total=timeout_sec)
            curr = url
            async with aiohttp.ClientSession(timeout=timeout, connector=_make_safe_connector()) as sess:
                for _ in range(max_redirects + 1):
                    if not await _is_safe_public_url_async(curr):
                        return None
                    async with sess.get(curr, headers=headers, allow_redirects=False) as resp:
                        if resp.status in (301, 302, 303, 307, 308):
                            loc = resp.headers.get("Location")
                            if not loc:
                                return None
                            curr = urljoin(curr, loc)
                            continue
                        if resp.status != 200:
                            return None
                        clen = resp.headers.get("Content-Length")
                        if clen and clen.isdigit() and int(clen) > max_bytes:
                            return None
                        data = await resp.content.read(max_bytes + 1)
                        if not data or len(data) > max_bytes:
                            return None
                        ctype = (resp.headers.get("Content-Type", "") or "application/octet-stream").split(";")[0].strip().lower()
                        return data, ctype
                return None
        except NET_ERRORS as e:
            _log.info("%s", f'[MEDIA] Lỗi tải URL ({url[:80]}): {e}')
            return None
    import urllib.error
    import urllib.request

    class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, hdrs, newurl):
            return None

    def _sync_get():
        opener = urllib.request.build_opener(_NoRedirectHandler())
        curr = url
        for _ in range(max_redirects + 1):
            if not _is_safe_public_url(curr):
                return None
            req = urllib.request.Request(curr, headers=headers)
            try:
                with opener.open(req, timeout=timeout_sec) as r:
                    data = r.read(max_bytes + 1)
                    if not data or len(data) > max_bytes:
                        return None
                    ctype = (r.headers.get("Content-Type", "") or "application/octet-stream").split(";")[0].strip().lower()
                    return data, ctype
            except urllib.error.HTTPError as e:
                if e.code in (301, 302, 303, 307, 308):
                    loc = e.headers.get("Location") if e.headers else None
                    if not loc:
                        return None
                    curr = urljoin(curr, loc)
                    continue
                return None
        return None
    try:
        return await asyncio.to_thread(_sync_get)
    except NET_ERRORS as e:
        _log.info("%s", f'[MEDIA] Lỗi tải URL fallback ({url[:80]}): {e}')
        return None


async def fetch_custom_emoji_bytes(emoji_id: str, animated: bool = False) -> tuple[bytes, str] | None:
    if not emoji_id or not re.fullmatch(r"\d{15,25}", str(emoji_id)):
        return None
    ext = "gif" if animated else "png"
    mime = "image/gif" if animated else "image/png"
    url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}?size=128&quality=lossless"
    res = await fetch_url_bytes_async(url, max_bytes=max(MAX_IMAGE_BYTES, 8 * 1024 * 1024), timeout_sec=8.0)
    if res:
        return res[0], mime
    return None


async def fetch_gif_bytes_from_url(url: str) -> tuple[bytes, str] | None:
    if not url:
        return None
    cap = max(MAX_IMAGE_BYTES, 8 * 1024 * 1024)
    res = await fetch_url_bytes_async(url, max_bytes=cap, timeout_sec=12.0)
    if not res:
        return None
    data, ctype = res
    if ctype.startswith(("image/", "video/")):
        return data, ctype
    if "text/html" in ctype:
        html_txt = data[:256 * 1024].decode("utf-8", errors="replace")
        m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', html_txt, re.IGNORECASE)
        if m:
            img_url = html.unescape(m.group(1))
            sub = await fetch_url_bytes_async(img_url, max_bytes=cap, timeout_sec=12.0)
            if sub and sub[1].startswith(("image/", "video/")):
                return sub
    return None


# ---------------------------------------------------------------------------
# Lọc biểu cảm (chặn ảnh chụp màn hình chat) & chống trùng lặp đa lớp
# ---------------------------------------------------------------------------

_SCREENSHOT_NAME_RE = re.compile(
    r"(?:screenshot|screen[_\-\s]?shot|screen[_\-\s]?capture|snipping|snip|"
    r"chup[_\-\s]?man[_\-\s]?hinh|anh[_\-\s]?chup|man[_\-\s]?hinh|"
    r"bandicam|lightshot|sharex|greenshot|clipboard[_\-\s]?\d|"
    r"^(?:img|pxl|dsc|photo)_20\d{6}_)",
    re.IGNORECASE,
)

_TENOR_ID_RE = re.compile(r"tenor\.com/(?:view/[^/?#]*-|[^/?#]*/)?(\d{6,})(?:[/?#]|$)", re.IGNORECASE)
_GIPHY_ID_RE = re.compile(r"giphy\.com/(?:gifs/(?:[^/?#]*-)?|media/)([a-zA-Z0-9]{8,})(?:[/?#]|$)", re.IGNORECASE)
_STRIP_QUERY_KEYS = frozenset({"width", "height", "format", "quality", "size", "ex", "is", "hm", "ref", "feature", "v"})


def compute_sha256_short(raw_bytes: bytes, length: int = 12) -> str:
    import hashlib
    return hashlib.sha256(raw_bytes or b"").hexdigest()[:length]


def normalize_media_url(url: str) -> str:
    """Chuẩn hóa URL GIF/Tenor/Giphy/CDN để chống trùng lặp khác tham số truy vấn."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    m_tenor = _TENOR_ID_RE.search(raw)
    if m_tenor:
        return f"tenor:{m_tenor.group(1)}"
    m_giphy = _GIPHY_ID_RE.search(raw)
    if m_giphy:
        return f"giphy:{m_giphy.group(1)}"
    try:
        from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
        parsed = urlparse(raw)
        scheme = "https" if parsed.scheme.lower() in ("http", "https") else parsed.scheme.lower()
        netloc = parsed.netloc.lower()
        path = parsed.path.rstrip("/")
        q_items = [
            (k.lower(), v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=False)
            if not k.lower().startswith("utm_") and k.lower() not in _STRIP_QUERY_KEYS
        ]
        q_items.sort()
        return urlunparse((scheme, netloc, path, "", urlencode(q_items), ""))
    except (ValueError, TypeError):
        return raw.lower().rstrip("/")


def compute_dhash(raw_bytes: bytes, hash_size: int = 8) -> str | None:
    """Tính perceptual dHash (64-bit hex) bằng Pillow để phát hiện ảnh meme trùng/resize/nén lại."""
    if not raw_bytes:
        return None
    try:
        import io
        from PIL import Image
        with Image.open(io.BytesIO(raw_bytes)) as im:
            im.seek(0)
            gray = im.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
            pixels = list(gray.get_flattened_data() if hasattr(gray, 'get_flattened_data') else gray.getdata())
        bits = 0
        row_w = hash_size + 1
        for r in range(hash_size):
            off = r * row_w
            for c in range(hash_size):
                bits = (bits << 1) | (1 if pixels[off + c] > pixels[off + c + 1] else 0)
        return f"{bits:0{(hash_size * hash_size) // 4}x}"
    # DecompressionBombError (Pillow) không phải OSError -> phải bắt tường minh.
    except (OSError, ValueError, TypeError, Image.DecompressionBombError):
        return None


def dhash_distance(hash_a: str, hash_b: str) -> int:
    """Khoảng cách Hamming giữa hai chuỗi hex dHash."""
    if not hash_a or not hash_b or len(hash_a) != len(hash_b):
        return 999
    try:
        return (int(hash_a, 16) ^ int(hash_b, 16)).bit_count()
    except ValueError:
        return 999


def _is_animated_image_bytes(raw_bytes: bytes, mime_type: str = "", filename: str = "") -> bool:
    low_m = (mime_type or "").lower()
    low_f = (filename or "").lower()
    if "gif" in low_m or low_f.endswith((".gif", ".apng")):
        return True
    if not raw_bytes:
        return False
    # Kiểm tra chữ ký GIF hoặc APNG (acTL) hoặc WebP animation (ANIM)
    if raw_bytes.startswith((b"GIF87a", b"GIF89a")):
        return True
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n") and b"acTL" in raw_bytes[:4096]:
        return True
    if len(raw_bytes) >= 16 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP" and b"ANIM" in raw_bytes[:128]:
        return True
    try:
        import io
        from PIL import Image
        with Image.open(io.BytesIO(raw_bytes)) as im:
            return bool(getattr(im, "is_animated", False)) or getattr(im, "n_frames", 1) > 1
    except (OSError, ValueError, Image.DecompressionBombError):
        return False


_CHAT_UI_MIN_MAX_SIDE = 500
_CHAT_UI_MIN_MIN_SIDE = 320
_DARK_UI_STRICT_MAX_SIDE = 600
# Ảnh có tỷ lệ pixel trong suốt từ mức này trở lên là sticker/icon nền trong suốt,
# không phải ảnh chụp màn hình -> bỏ qua toàn bộ rule nền tối/AMOLED/nền phẳng.
_TRANSPARENT_SKIP_RATIO = 0.20
_AMOLED_MAX_TRANSPARENT_RATIO = 0.05


def _looks_like_chat_screenshot(im) -> str | None:
    """Phát hiện ảnh chụp màn hình chat (Discord dark/AMOLED/light, nền phẳng lớn, tỷ lệ dọc/ngang màn hình)."""
    w, h = im.size
    if w < 24 or h < 24:
        return "too_small"
    ratio_tall = h / max(1, w)
    ratio_wide = w / max(1, h)
    # Ảnh chụp điện thoại dạng dọc rất dài (vd: 1080x2340, 720x1600)
    if h > w and ratio_tall >= 1.75 and h >= 900:
        return "tall_phone_screenshot"
    # Ảnh chụp màn hình máy tính kích thước lớn dạng ngang
    if w >= 1400 and h >= 750 and ratio_wide >= 1.65:
        return "desktop_screenshot_size"
    # Ảnh tĩnh quá lớn (không giống meme/sticker/icon)
    if max(w, h) >= 2200:
        return "oversized_static_image"

    # Phân tích màu nền chủ đạo (Discord dark, AMOLED gần đen tuyền, chat trắng phẳng lớn)
    if max(w, h) >= _CHAT_UI_MIN_MAX_SIDE and min(w, h) >= _CHAT_UI_MIN_MIN_SIDE:
        # Ảnh PNG/WebP/GIF trong suốt: convert("RGB") biến pixel alpha thành đen tuyền và
        # sẽ bị đếm nhầm là nền AMOLED -> phải tách riêng kênh alpha trước khi resize.
        has_alpha = im.mode in ("RGBA", "LA") or ("transparency" in im.info)
        if has_alpha:
            thumb = im.convert("RGBA").resize((96, 96))
            total = thumb.width * thumb.height
            # Chỉ pixel đục (alpha >= 128) mới phản ánh nền thật của UI chat
            pixels = [
                (r, g, b)
                for r, g, b, a in (thumb.get_flattened_data() if hasattr(thumb, "get_flattened_data") else thumb.getdata())
                if a >= 128
            ]
            opaque_total = len(pixels)
            transparent_ratio = (total - opaque_total) / total if total else 1.0
        else:
            thumb = im.convert("RGB").resize((96, 96))
            pixels = list(thumb.get_flattened_data() if hasattr(thumb, 'get_flattened_data') else thumb.getdata())
            opaque_total = len(pixels)
            transparent_ratio = 0.0
        # Nền trong suốt thực sự = sticker/icon, không phải ảnh chụp màn hình
        if opaque_total > 0 and transparent_ratio < _TRANSPARENT_SKIP_RATIO:
            discord_dark_px = 0
            amoled_px = 0
            light_flat_px = 0
            buckets: dict[tuple[int, int, int], int] = {}
            for r, g, b in pixels:
                # Tông nền Discord dark (#1e1f22 - #383a40)
                if 24 <= r <= 62 and 25 <= g <= 65 and 28 <= b <= 72 and abs(r - g) <= 8 and abs(g - b) <= 10:
                    discord_dark_px += 1
                # Tông nền AMOLED/gần đen tuyền (#000000 - #141414)
                if r <= 20 and g <= 20 and b <= 20:
                    amoled_px += 1
                # Tông nền chat sáng trắng/xám nhạt (#f2f3f5 - #ffffff)
                if r >= 238 and g >= 238 and b >= 238:
                    light_flat_px += 1
                key = (r >> 4, g >> 4, b >> 4)
                buckets[key] = buckets.get(key, 0) + 1
            dark_ratio = discord_dark_px / opaque_total
            amoled_ratio = amoled_px / opaque_total
            # Ảnh chụp chat desktop/điện thoại cỡ lớn (loại trừ icon/sticker nhỏ)
            is_large = max(w, h) >= _DARK_UI_STRICT_MAX_SIDE and min(w, h) >= _CHAT_UI_MIN_MIN_SIDE
            # Discord dark mode bị nén/resize làm tỷ lệ nền tối tụt dưới 55% nhưng vẫn >= 45%
            if is_large and dark_ratio >= 0.45:
                return "discord_dark_chat_ui"
            if dark_ratio >= 0.55:
                return "discord_dark_chat_ui"
            # AMOLED: nền gần đen tuyền chiếm ưu thế (hoặc cộng dồn với tông Discord dark)
            if (
                is_large
                and transparent_ratio < _AMOLED_MAX_TRANSPARENT_RATIO
                and (amoled_ratio >= 0.50 or (dark_ratio + amoled_ratio) >= 0.58)
            ):
                return "amoled_dark_chat_ui"
            dominant_ratio = max(buckets.values()) / opaque_total
            if light_flat_px / opaque_total >= 0.68 and max(w, h) >= 650:
                return "light_chat_screenshot"
            if dominant_ratio >= 0.72 and max(w, h) >= 700 and min(w, h) >= 420:
                return "flat_ui_screenshot"
    return None


def evaluate_media_for_collection(
    raw_bytes: bytes,
    mime_type: str = "image/png",
    filename: str = "",
    content_hint: str = "",
    is_sticker: bool = False,
    is_emoji: bool = False,
) -> tuple[bool, str, str]:
    """
    Đánh giá media trước khi thu thập:
    Trả về (accepted, category_folder, reason).
    - category_folder thuộc: 'gifs', 'stickers', 'icons', 'memes'.
    - Từ chối ảnh chụp màn hình chat và ảnh tĩnh quá lớn/không phải biểu cảm.
    """
    if is_emoji:
        is_anim = _is_animated_image_bytes(raw_bytes, mime_type, filename)
        return True, ("gifs" if is_anim else "icons"), "emoji"
    if is_sticker:
        return True, "stickers", "discord_sticker"
    if not raw_bytes:
        return False, "", "empty_bytes"

    if _is_animated_image_bytes(raw_bytes, mime_type, filename):
        return True, "gifs", "animated_media"

    # Chặn theo tên tệp chụp màn hình rõ ràng
    base_name = (filename or "").rsplit("/", 1)[-1]
    if base_name and _SCREENSHOT_NAME_RE.search(base_name):
        return False, "", f"screenshot_filename:{base_name}"

    try:
        import io
        from PIL import Image
        with Image.open(io.BytesIO(raw_bytes)) as im:
            w, h = im.size
            has_alpha = im.mode in ("RGBA", "LA") or ("transparency" in im.info)
            reason = _looks_like_chat_screenshot(im)
            if reason:
                return False, "", reason
            # Phân loại tự động: icon nhỏ/trong suốt vs sticker vs meme tĩnh
            if max(w, h) <= 256:
                return True, "icons", "small_icon"
            if has_alpha and max(w, h) <= 600:
                return True, "stickers", "transparent_sticker"
            return True, "memes", "static_meme"
    except (OSError, ValueError, TypeError, Image.DecompressionBombError):
        # Không mở được bằng Pillow nhưng vẫn có bytes ảnh hợp lệ
        return False, "", "unreadable_static_image"
