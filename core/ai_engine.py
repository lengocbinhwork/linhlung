from core.logger_setup import get_logger
_log = get_logger("ai_engine")

import asyncio
import re
import threading
import time

try:
    from google.genai import types
except ImportError:
    types = None

from core.config import (
    FALLBACK_MODELS,
    get_cached_gemini_clients,
    get_characters_config,
)
from services.discord_sender import (
    LAST_AI_SPOKE_TS,
    MIN_WEBHOOK_GAP_SEC,
    _apply_emotion_effects,
    _resolve_custom_media_pool,
    get_bot_client,
    get_last_ai_spoke_ts,
    get_last_spoken_char_key,
    last_emotion_media_ts,
    last_spoken_char_key,
    last_webhook_sent_ts,
    register_bot_client,
    set_last_spoken_char_key,
    send_webhook,
    webhook_lock,
)
from services.db_core import record_api_usage
from core.memory_engine import (
    append_memory,
    format_history,
)
from core.thinking_engine import (
    build_generation_params,
    build_thinking_context,
    parse_thought_and_reply,
    record_character_thought,
)
from services.utils import (
    clean_awkward_words,
    clean_ayin_style,
    clean_reply_text,
    normalize_spoken_coordinates,
    strip_repetitive_openers,
    strip_rp_action_markup,
    write_daily_log,
)
from services.web_research import (
    _discover_locks,
    _public_web_search_async,
    auto_discover_knowledge_if_missing,
    extract_facts_with_gemini_sync,
    learn_from_message_bg,
    should_attempt_learning,
    state_lock,
)

last_reply_time = {"char_1": 0.0, "char_2": 0.0}
_API_KEY_COOLDOWN_UNTIL: dict[int, float] = {}
_API_RR_CURSOR = 0
_API_POOL_LOCK = threading.Lock()
_API_COOLDOWN_SEC = 90.0
_API_AUTH_COOLDOWN_SEC = 3600.0  # Khóa tạm 60 phút cho key lỗi 401/403

_COHERENCE_NOTE = (
    "Bộ lọc tự kiểm tra trước khi xuất lời thoại:\n"
    "1) Chỉ xuất lời thoại trực tiếp, ngắn gọn 1 đoạn liền mạch (1-2 câu). TUYỆT ĐỐI KHÔNG dùng *...*, (...) hay [...] để miêu tả hành động/biểu cảm.\n"
    "2) Không lặp lại từ đệm (Hừm, Ừm, Hừ, Hì hì, Haha, Ôi dào, Tỷ cứ khéo lo...) vừa xuất hiện ở 2-3 lượt trước; đa số câu vào thẳng ý chính.\n"
    "3) AYin: hạn chế tối đa 'thanh kiếm không có mắt' và không kết thúc liên tiếp các câu bằng ', Jessica.'; vừa đanh đá/dọa kiếm vừa ngầm quan tâm nhắc nhở.\n"
    "4) Vai vế cố định: AYin là tỷ tỷ (chị lớn), Jessica là muội muội (em nhỏ) — luôn giữ đúng xưng hô tỷ-muội (Jessica gọi AYin là tỷ/tỷ tỷ, tự xưng muội; AYin gọi Jessica là muội/nha đầu, tự xưng tỷ/ta), tuyệt đối không đảo ngược; cả hai đều là nữ, giữ nhất quán đại từ nữ tính, không dùng từ kỹ thuật như GIF, icon, emoji, emoij.\n"
    "5) Tọa độ và con số: mọi tọa độ game BẮT BUỘC viết bằng chữ số chuẩn dạng (x, y) như (905, 593), TUYỆT ĐỐI KHÔNG viết tọa độ bằng chữ (cấm viết 'chín trăm linh năm phẩy năm trăm chín mươi ba', 'chín lẻ năm phẩy năm chín ba'). Các mốc giờ/điểm/số lượng trong game cũng ưu tiên dùng chữ số (60 điểm, 20:00, 50 lần).\n"
    "6) Ngoại lệ tôn kính: nếu có [NGOẠI LỆ TÔN KÍNH BẮT BUỘC] trong tình huống, tuyệt đối giữ thái độ lễ phép, dịu dàng, tôn trọng; cấm đanh đá, vô lễ hay hăm dọa.\n"
    "7) Không bịa tọa độ: chỉ nêu tọa độ (x, y) khi có thật trong Tri thức/Lịch sử ở trên; khi tán gẫu nhập vai tuyệt đối không tự nghĩ ra cặp số tọa độ ngẫu nhiên, hãy dùng tên địa danh.\n"
    "8) Không hứa lèo hay thay thế map khác: nếu Tri thức ở trên chưa có dữ liệu của đúng bản đồ/chủ đề được hỏi, PHẢI nói thẳng là hiện chưa có ghi chép, TUYỆT ĐỐI KHÔNG hứa 'đợi lục sổ tay/tìm lại' hay lấy tọa độ map khác đắp vào."
)


_COORD_PAIR_RE = re.compile(r"\(\s*(\d{2,4})\s*,\s*(\d{2,4})\s*\)|(?<!\d)(\d{3,4})\s*,\s*(\d{3,4})(?!\d)")


def sanitize_hallucinated_coordinates(
    reply_text: str,
    knowledge_context: str = "",
    archive_context: str = "",
    media_context: str = "",
    is_guide: bool = False,
) -> str:
    if not reply_text:
        return reply_text
    grounded_src = f"{knowledge_context or ''}\n{archive_context or ''}\n{media_context or ''}"
    allowed = {(m.group(1) or m.group(3), m.group(2) or m.group(4)) for m in _COORD_PAIR_RE.finditer(grounded_src)}

    _any_coord_re = re.compile(
        r"(?:tọa độ\s*)?\(\s*(\d{2,4})\s*,\s*(\d{2,4})\s*\)|(?:tọa độ\s+)(\d{2,4})\s*,\s*(\d{2,4})",
        re.IGNORECASE,
    )

    def _replace_match(m: re.Match) -> str:
        x = m.group(1) or m.group(3)
        y = m.group(2) or m.group(4)
        if (x, y) in allowed:
            return f"({x}, {y})"
        return "khu vực lân cận"

    cleaned = _any_coord_re.sub(_replace_match, reply_text)
    return re.sub(r"\s{2,}", " ", cleaned).strip()

_GUIDE_COHERENCE_NOTE = (
    "Quy tắc chế độ tra cứu hướng dẫn (BẮT BUỘC):\n"
    "1) Trình bày ĐẦY ĐỦ dữ liệu từ phần Tri thức ở trên (tên nhiệm vụ, Bản đồ/Map lớn như Biện Kinh/Hàng Châu/Côn Lôn Hư..., loại & phẩm cấp nếu có, vị trí cụ thể & tọa độ chuẩn dạng (x, y), điều kiện kích hoạt/tiền đề, và cách thực hiện/kết cục) thành gạch đầu dòng rõ ràng — KHÔNG đặt tên map trong ngoặc vuông [...] và KHÔNG bị ép rút gọn thành 1-2 câu.\n"
    "2) MỖI LẦN thành viên hỏi, LUÔN trả lời đầy đủ toàn bộ thông tin trên; TUYỆT ĐỐI KHÔNG lấy lý do 'đã nói rồi / hỏi hoài / tự xem lại' để cắt bớt hoặc bỏ sót cách kích hoạt.\n"
    "3) Chỉ nêu tọa độ (x, y), NPC, kỹ năng và bước làm CÓ THẬT trong phần Tri thức ở trên; KHÔNG tự bịa thêm bước làm hay chiêu thức.\n"
    "4) Giữ đúng xưng hô tỷ-muội nữ tính và giọng điệu nhân vật ở câu dẫn ngắn, không dùng *...* hay [...]."
)


def _inject_coherence_prompt(payload, is_guide: bool = False):
    if isinstance(payload, str) and payload.strip():
        if is_guide:
            if "Quy tắc chế độ tra cứu hướng dẫn" in payload:
                return payload
            return f"{payload.rstrip()}\n\n{_GUIDE_COHERENCE_NOTE}"
        if "Quy tắc đối đáp tự nhiên:" in payload:
            return payload
        return f"{payload.rstrip()}\n\n{_COHERENCE_NOTE}"
    return payload


def generate_reply_sync(
    char_key: str,
    instruction: str,
    is_guide: bool = False,
    archive_context: str = "",
    knowledge_context: str = "",
    media_context: str = "",
    image_attachments: list[dict] | None = None,
) -> str:
    if types is None:
        raise RuntimeError("Thiếu thư viện google-genai.")
    chars = get_characters_config()["characters"]
    char = chars[char_key]
    pool_entries = list(get_cached_gemini_clients())
    char_client = char.get("client")
    if char_client is not None:
        pool_entries = [(0, len(pool_entries) + 1, char_client)] + [
            e for e in pool_entries if e[2] is not char_client
        ]
    if not pool_entries:
        raise RuntimeError(f"Chưa cấu hình GEMINI_API_KEY cho {char['name']}")

    extra = []
    if knowledge_context:
        extra.append(f"Tri thức bang hội & thông tin đã tự học liên quan:\n{knowledge_context}")
    if archive_context:
        extra.append(f"Dữ liệu truy tìm được từ nhật ký lịch sử các ngày trước:\n{archive_context}")
    if media_context:
        extra.append(f"Nội dung tài liệu trích xuất từ ảnh/link đính kèm:\n{media_context}")

    thinking_ctx = build_thinking_context(char_key, char)
    recent_hist = format_history(limit=6)
    prompt = (
        f"Lịch sử trò chuyện gần đây:\n{recent_hist}"
        + ("\n\n" + "\n\n".join(extra) if extra else "")
        + (f"\n\n{thinking_ctx}" if thinking_ctx else "")
        + f"\n\nTình huống hiện tại: {instruction}"
    )

    contents_payload: str | list = _inject_coherence_prompt(prompt, is_guide=is_guide)
    if image_attachments:
        parts: list = [_inject_coherence_prompt(prompt, is_guide=is_guide)]
        for img in image_attachments:
            parts.append(types.Part.from_bytes(data=img["bytes"], mime_type=img["mime_type"]))
        contents_payload = parts

    gen_params = build_generation_params(char, is_guide, archive_context, media_context, instruction)
    budget = int(gen_params.get("thinking_budget", 0) or 0)
    global _API_RR_CURSOR
    now_mono = time.monotonic()
    # Xoay vòng round-robin và ưu tiên key không đang cooldown (an toàn đa luồng)
    n_pool = len(pool_entries)
    with _API_POOL_LOCK:
        start_idx = _API_RR_CURSOR % n_pool
        _API_RR_CURSOR = (_API_RR_CURSOR + 1) % n_pool
        rotated = pool_entries[start_idx:] + pool_entries[:start_idx]
        active_entries = [e for e in rotated if _API_KEY_COOLDOWN_UNTIL.get(id(e[2]), 0.0) <= now_mono]
        if not active_entries:
            active_entries = sorted(rotated, key=lambda e: _API_KEY_COOLDOWN_UNTIL.get(id(e[2]), 0.0))

    last_err = None
    for _k_idx, _k_tot, gemini_client in active_entries:
        if gemini_client is None:
            continue
        for model_name in FALLBACK_MODELS:
            try:
                cfg_kwargs = {
                    "system_instruction": char["prompt"],
                    "temperature": gen_params["temperature"],
                    "max_output_tokens": gen_params["max_output_tokens"],
                }
                if budget > 0 and hasattr(types, "ThinkingConfig"):
                    cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=budget)
                try:
                    resp = gemini_client.models.generate_content(
                        model=model_name,
                        contents=contents_payload,
                        config=types.GenerateContentConfig(**cfg_kwargs),
                    )
                except Exception as te:
                    if "thinking_config" in cfg_kwargs:
                        cfg_kwargs.pop("thinking_config", None)
                        resp = gemini_client.models.generate_content(
                            model=model_name,
                            contents=contents_payload,
                            config=types.GenerateContentConfig(**cfg_kwargs),
                        )
                    else:
                        raise te
                raw_out = getattr(resp, "text", None) or ""
                mood, thought, public_reply = parse_thought_and_reply(raw_out)
                if thought:
                    record_character_thought(char_key, thought, mood)
                cleaned = clean_reply_text(public_reply)
                if cleaned:
                    out_txt = normalize_spoken_coordinates(strip_rp_action_markup(clean_awkward_words(cleaned)))
                    out_txt = sanitize_hallucinated_coordinates(out_txt, knowledge_context=knowledge_context, archive_context=archive_context, media_context=media_context, is_guide=is_guide)
                    out_txt = strip_repetitive_openers(out_txt, recent_history_text=recent_hist)
                    if char_key == "char_2":
                        out_txt = clean_ayin_style(out_txt, recent_history_text=recent_hist)
                    record_api_usage("reply", ok=True, input_chars=len(prompt or ""), output_chars=len(out_txt))
                    return out_txt
            except Exception as e:
                last_err = e
                err_low = str(e).lower()
                if "401" in err_low or "403" in err_low or "api_key_invalid" in err_low or "invalid api key" in err_low:
                    with _API_POOL_LOCK:
                        _API_KEY_COOLDOWN_UNTIL[id(gemini_client)] = time.monotonic() + _API_AUTH_COOLDOWN_SEC
                    record_api_usage("reply", ok=False, err_auth=True, input_chars=len(prompt or ""))
                    break
                if "429" in err_low or "resource_exhausted" in err_low or "quota" in err_low:
                    with _API_POOL_LOCK:
                        _API_KEY_COOLDOWN_UNTIL[id(gemini_client)] = time.monotonic() + _API_COOLDOWN_SEC
                    record_api_usage("reply", ok=False, err_429=True, input_chars=len(prompt or ""))
                    break  # Chuyển ngay sang API key kế tiếp thay vì thử tiếp model trên key bị 429
                if "invalid_argument" in err_low or "unable to process input image" in err_low or re.search(r"\b400\b", err_low):
                    raise RuntimeError(f"Lỗi 400 INVALID_ARGUMENT từ dữ liệu đầu vào cho {char['name']}: {e}") from e
                continue
    raise RuntimeError(f"Tất cả model thất bại cho {char['name']}: {last_err}")



async def speak_as(
    char_key: str,
    instruction: str,
    mention_user_ids: list[int] | None = None,
    is_guide: bool = False,
    log_tag: str = "AI_REPLY",
    archive_context: str = "",
    knowledge_context: str = "",
    media_context: str = "",
    image_attachments: list[dict] | None = None,
    target_channel_id: int | None = None,
) -> bool:
    chars = get_characters_config()["characters"]
    char = chars[char_key]
    try:
        reply = await asyncio.to_thread(
            generate_reply_sync,
            char_key,
            instruction,
            is_guide,
            archive_context,
            knowledge_context,
            media_context,
            image_attachments,
        )
    except Exception as e:
        _log.info("%s", f"[AI] Lỗi tạo câu cho {char['name']}: {e}")
        return False

    if mention_user_ids:
        prefix = " ".join(f"<@{uid}>" for uid in dict.fromkeys(mention_user_ids) if uid)
        if prefix and not re.search(rf"(?<!\d){re.escape(prefix)}(?!\d)", reply):
            reply = f"{prefix} {reply}".strip()
    reply, media_file = _apply_emotion_effects(char_key, reply, is_guide=is_guide)
    ok = await send_webhook(char_key, reply, mention_user_ids=mention_user_ids, attachment_path=media_file, target_channel_id=target_channel_id)
    if ok:
        async with state_lock:
            await asyncio.to_thread(append_memory, char["name"], reply, log_tag)
            last_reply_time[char_key] = asyncio.get_running_loop().time()
            set_last_spoken_char_key(char_key)
    return ok


def get_api_key_health(total_keys: int = 0) -> dict[str, int]:
    """Trả về số key đang tạm nghỉ (cooldown) theo trạng thái bộ nhớ."""
    now_mono = time.monotonic()
    cooling = sum(1 for ts in _API_KEY_COOLDOWN_UNTIL.values() if ts > now_mono)
    tot = max(int(total_keys), cooling)
    return {"total": tot, "cooling": cooling, "healthy": max(0, tot - cooling)}
