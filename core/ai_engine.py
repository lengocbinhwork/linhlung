from core.logger_setup import get_logger
from shared.app_state import get_state
_log = get_logger("ai_engine")

import asyncio
import hashlib
import json
import math
import os
import random
import re
import threading
from typing import Any
import time

try:
    from google.genai import types
except ImportError:
    types = None  # type: ignore[assignment]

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
from services.db_core import _DB_LOCK, _connect, record_api_usage
from shared.errors import AI_ERRORS, DB_ERRORS, JSON_ERRORS
from core.memory_engine import (
    append_memory,
    format_history,
    get_recent_messages_for_speakers,
    get_recent_speaker_messages,
)
from core.thinking_engine import (
    build_generation_params,
    build_thinking_context,
    parse_thought_and_reply,
    record_character_thought,
)
from services.utils import (
    clean_awkward_words,
    clean_broken_or_mismatched_emojis,
    clean_character_style,
    clean_reply_text,
    dedupe_repeated_phrase,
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
from services.ai_quota_store import (
    build_reply_cache_key,
    check_channel_token_budget,
    estimate_tokens,
    get_cached_reply,
    get_cooling_key_count,
    get_key_cooldown_until,
    get_key_fingerprint,
    record_channel_token_usage,
    set_cached_reply,
    set_key_cooldown,
)

last_reply_time = {"char_1": 0.0, "char_2": 0.0}
_API_KEY_COOLDOWN_UNTIL: dict[int, float] = {}
_API_POOL_LOCK = threading.Lock()
_API_COOLDOWN_SEC = 90.0
_API_AUTH_COOLDOWN_SEC = 3600.0  # Khóa tạm 60 phút cho key lỗi 401/403

_COHERENCE_NOTE = (
    "Bộ lọc tự kiểm tra trước khi xuất lời thoại:\n"
    "1) Chỉ xuất lời thoại trực tiếp, ngắn gọn 1 đoạn liền mạch (1-2 câu). TUYỆT ĐỐI KHÔNG dùng *...*, (...) hay [...] để miêu tả hành động/biểu cảm.\n"
    "2) Không lặp lại từ đệm (Hừm, Ừm, Hừ, Hì hì, Haha, Ôi dào, Chà...) hay từ tiếng Anh (fact, style, powerful, perfect...) vừa xuất hiện ở 2-3 lượt trước; đa số câu vào thẳng ý chính.\n"
    "3) Jessica (Cửu Linh — DPS chủ lực): đại tỷ tỷ trưởng thành, tự tin, thẳng thắn, phóng khoáng kiểu du học sinh về nước; chêm từ tiếng Anh tự nhiên ở khoảng 25-35% lượt thoại và không lặp từ tiếng Anh vừa dùng ở 2-3 lượt trước; khi vào phó bản thì rất tập trung.\n"
    "4) Mị Tỷ (Hóa Cốt Mị — Tố Vấn, trị liệu/hồi sinh): dịu dàng, ân cần, trách nhiệm cao và hơi cầu toàn; hay an ủi đồng đội, chủ động nhận lỗi về mình và nhắc mọi người chăm luyện võ công; gọi Jessica là 'Jessica'/'em'/'cô ấy', tự xưng 'tỷ'/'Mị'/'ta'. Cả hai đều là nữ, giữ nhất quán đại từ nữ tính, không dùng từ kỹ thuật như GIF, icon, emoji, emoij.\n"
    "5) Tọa độ và con số: mọi tọa độ game BẮT BUỘC viết bằng chữ số chuẩn dạng (x, y) như (905, 593), TUYỆT ĐỐI KHÔNG viết tọa độ bằng chữ (cấm viết 'chín trăm linh năm phẩy năm trăm chín mươi ba', 'chín lẻ năm phẩy năm chín ba'). Các mốc giờ/điểm/số lượng trong game cũng ưu tiên dùng chữ số (60 điểm, 20:00, 50 lần).\n"
    "6) Ngoại lệ tôn kính: nếu có [NGOẠI LỆ TÔN KÍNH BẮT BUỘC] trong tình huống, tuyệt đối giữ thái độ lễ phép, dịu dàng, tôn trọng; cấm đanh đá, vô lễ hay hăm dọa.\n"
    "7) Không bịa tọa độ: chỉ nêu tọa độ (x, y) khi có thật trong Tri thức/Lịch sử ở trên; khi tán gẫu nhập vai tuyệt đối không tự nghĩ ra cặp số tọa độ ngẫu nhiên, hãy dùng tên địa danh.\n"
    "8) Không hứa lèo hay thay thế map khác: nếu Tri thức ở trên chưa có dữ liệu của đúng bản đồ/chủ đề được hỏi, PHẢI nói thẳng là hiện chưa có ghi chép, TUYỆT ĐỐI KHÔNG hứa 'đợi lục sổ tay/tìm lại' hay lấy tọa độ map khác đắp vào."
)


_COORD_PAIR_RE = re.compile(r"\(\s*(\d{2,4})\s*,\s*(\d{2,4})\s*\)|(?<!\d)(\d{3,4})\s*,\s*(\d{3,4})(?!\d)")
_COORD_NEAR_AREA_RE = re.compile(r"khu\s+vực\s+lân\s+cận", re.IGNORECASE | re.UNICODE)
_LOCATION_BEFORE_COORD_RE = re.compile(
    r"(?<!\w)(?:khu\s*vực|tại|ở|góc|bản\s*đồ|gần|cạnh|quanh)\s*$",
    re.IGNORECASE | re.UNICODE,
)
_AUTO_CHAT_MARKER = "[AUTOCHAT]"


def _tidy_coordinate_gap(text: str) -> str:
    """Dọn khoảng trắng/dấu câu/giới từ treo còn lại sau khi bỏ một tọa độ không có thật."""
    s = text or ""
    dangling_prep = r"(?:ngay\s+tại|tại\s+điểm|tại|của|ở|góc|gần|cạnh|quanh)"
    # Dọn giới từ bị treo ngay trước dấu câu hoặc liên từ/mở đầu mệnh đề TRƯỚC khi xoá khoảng trắng.
    s = re.sub(
        rf"(?<!\w){dangling_prep}(?!\w)\s*(?=[,.;:!?…]|(?:để|rồi|nhé|nha|nè|xem)(?!\w))",
        "",
        s,
        flags=re.IGNORECASE | re.UNICODE,
    )
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\s+([,.;:!?…])", r"\1", s)
    s = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", s)
    s = re.sub(r"([,!?])\1+", r"\1", s)
    s = re.sub(r"([,;:])\s*([.!?…])", r"\2", s)
    s = re.sub(r"([.!?…])\s*([,;:])", r"\1", s)
    s = re.sub(r"^[\s,;:]+", "", s)
    s = re.sub(
        rf"\s+{dangling_prep}(?!\w)\s*$",
        "",
        s,
        flags=re.IGNORECASE | re.UNICODE,
    )
    s = re.sub(r"[ \t]{2,}", " ", s)
    return re.sub(r"\s{2,}", " ", s).strip()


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
    already_near_area = bool(_COORD_NEAR_AREA_RE.search(reply_text))

    def _replace_match(m: re.Match) -> str:
        x = m.group(1) or m.group(3)
        y = m.group(2) or m.group(4)
        if (x, y) in allowed:
            return f"({x}, {y})"
        # Đứng sau "khu vực/tại/ở..." hoặc câu đã có "khu vực lân cận" thì thay bằng rỗng,
        # tránh sinh "khu vực khu vực lân cận" / "khu vực lân cận của khu vực lân cận".
        if already_near_area or _LOCATION_BEFORE_COORD_RE.search(reply_text[: m.start()]):
            return ""
        return "khu vực lân cận"

    cleaned = _any_coord_re.sub(_replace_match, reply_text)
    cleaned = _tidy_coordinate_gap(cleaned)
    return dedupe_repeated_phrase(cleaned)


def _get_synonym_map() -> dict[str, str]:
    """Đọc SYNONYM_MAP từ cấu hình nhân vật (data/characters.json); thiếu thì trả rỗng."""
    try:
        raw = get_characters_config().get("SYNONYM_MAP") or {}
    except (KeyError, TypeError, ValueError, OSError, AttributeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    syn: dict[str, str] = {}
    for key, val in raw.items():
        k = str(key or "").strip().lower()
        v = str(val or "").strip().lower()
        if k and v:
            syn[k] = v
    return syn


def _normalize_text_tokens(text: str) -> list[str]:
    """Tách từ đã hạ chữ + đồng nghĩa hoá theo SYNONYM_MAP (giữ thứ tự)."""
    low = (text or "").lower()
    low = re.sub(r"https?://\S+", " ", low)
    low = re.sub(r"<@[!&]?\d+>", " ", low)
    syn = _get_synonym_map()
    tokens: list[str] = []
    for tok in re.findall(r"[^\W_]+", low, flags=re.UNICODE):
        if len(tok) <= 1 or tok.isdigit():
            continue
        mapped = syn.get(tok, tok)
        for part in mapped.split():
            if len(part) > 1 and not part.isdigit():
                tokens.append(part)
    return tokens


def _text_token_set(text: str) -> set[str]:
    """Tập từ đã chuẩn hoá để đo Jaccard (bỏ mention/URL/dấu câu, giữ tiếng Việt có dấu)."""
    return set(_normalize_text_tokens(text))


def _jaccard_sets(a: set[Any], b: set[Any]) -> float:
    if not a or not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _bigram_set(tokens: list[str]) -> set[tuple[str, str]]:
    return {(tokens[i], tokens[i + 1]) for i in range(len(tokens) - 1)}


_OPENING_MATCH_WORDS = 6


def max_similarity_to_recent(candidate: str, recent_texts: list[str]) -> float:
    """Điểm giống câu ứng viên với tin gần nhất (0..1), thuần stdlib, không đọc DB/gọi API.

    Kết hợp unigram Jaccard + bigram Jaccard (chuẩn hoá SYNONYM_MAP) và kiểm tra riêng
    6 từ mở đầu so với 5 tin gần nhất; trùng khuôn mở câu tính điểm 1.0.
    """
    cand_tokens = _normalize_text_tokens(candidate)
    if not cand_tokens:
        return 0.0
    cand_set = set(cand_tokens)
    cand_bigrams = _bigram_set(cand_tokens)
    texts = [str(x) for x in (recent_texts or []) if str(x).strip()]
    if not texts:
        return 0.0
    recent_window_start = max(0, len(texts) - 5)
    best = 0.0
    for idx, recent in enumerate(texts):
        other_tokens = _normalize_text_tokens(recent)
        if not other_tokens:
            continue
        uni = _jaccard_sets(cand_set, set(other_tokens))
        bi = _jaccard_sets(cand_bigrams, _bigram_set(other_tokens))
        best = max(best, uni, bi)
        if (
            idx >= recent_window_start
            and len(cand_tokens) >= _OPENING_MATCH_WORDS
            and len(other_tokens) >= _OPENING_MATCH_WORDS
            and cand_tokens[:_OPENING_MATCH_WORDS] == other_tokens[:_OPENING_MATCH_WORDS]
        ):
            return 1.0
    return best


def is_too_similar_to_recent(candidate: str, recent_texts: list[str], threshold: float = 0.55) -> bool:
    """True nếu câu ứng viên trùng lặp ý/cụm từ quá mức so với các tin gần nhất.

    Hàm thuần, chỉ dùng thư viện chuẩn: Jaccard unigram + bigram (có chuẩn hoá
    SYNONYM_MAP) và so khớp 6 từ mở đầu; không đọc DB/không gọi API.
    """
    try:
        limit = max(0.0, min(1.0, float(threshold)))
    except (TypeError, ValueError):
        limit = 0.55
    return max_similarity_to_recent(candidate, recent_texts) >= limit


_REPEAT_EN_WORD_RE = re.compile(r"(?<![A-Za-z])[A-Za-z][A-Za-z'’-]{2,}(?![A-Za-z])")
_REPEAT_WORD_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)
_REPEAT_STOPWORDS = {
    "là", "của", "và", "có", "không", "một", "này", "đó", "thì", "mà", "để", "với",
    "cho", "trong", "ra", "vào", "lên", "xuống", "rồi", "nhé", "nha", "ạ", "đã",
    "đang", "sẽ", "cũng", "vẫn", "chỉ", "rất", "quá", "lắm", "thế", "vậy", "như",
    "khi", "nếu", "vì", "nên", "nhưng", "hoặc", "tôi", "tỷ", "muội", "em", "cô",
    "ấy", "mình", "bạn", "mọi", "người", "jessica", "mị", "char_1", "char_2",
    "the", "and", "you", "for", "with", "this", "that", "just", "very", "really",
    "ok", "okay",
}


def _extract_repeat_terms(raw: str) -> set[str]:
    """Các ứng viên lặp trong một tin: từ tiếng Anh + cụm 2-3 từ (bỏ stopword thuần)."""
    low = str(raw or "").lower()
    words = [w for w in _REPEAT_WORD_RE.findall(low) if w]
    found: set[str] = set()
    for word in set(_REPEAT_EN_WORD_RE.findall(low)):
        if word not in _REPEAT_STOPWORDS:
            found.add(word)
    for n in (2, 3):
        for idx in range(0, max(0, len(words) - n + 1)):
            gram = words[idx:idx + n]
            if len(gram) < 2 or all(w in _REPEAT_STOPWORDS for w in gram):
                continue
            found.add(" ".join(gram))
    return found


def _find_repeated_terms(
    messages: list[str],
    max_terms: int = 6,
    peer_recent_messages: list[str] | None = None,
) -> list[str]:
    """Tìm cụm 2-3 từ và từ tiếng Anh lặp lại trong tin của nhân vật hoặc lặp chéo với nhân vật kia."""
    own_counts: dict[str, int] = {}
    for raw in (messages or [])[:4]:
        for term in _extract_repeat_terms(str(raw or "")):
            own_counts[term] = own_counts.get(term, 0) + 1
    peer_counts: dict[str, int] = {}
    for raw in (peer_recent_messages or [])[-15:]:
        for term in _extract_repeat_terms(str(raw or "")):
            peer_counts[term] = peer_counts.get(term, 0) + 1
    scores: dict[str, int] = {}
    for term, count in own_counts.items():
        if count >= 2:
            scores[term] = count
    for term, peer_count in peer_counts.items():
        own_count = own_counts.get(term, 0)
        if peer_count >= 2 or (own_count >= 1 and peer_count >= 1):
            scores[term] = max(scores.get(term, 0), own_count + peer_count)
    repeated = sorted(scores.items(), key=lambda item: (-item[1], -len(item[0]), item[0]))
    return [term for term, _ in repeated[:max(1, int(max_terms))]]


def _build_anti_repeat_block(
    char_key: str,
    recent_messages: list[str],
    peer_recent_messages: list[str] | None = None,
) -> str:
    lines: list[str] = []
    repeated = _find_repeated_terms(recent_messages, peer_recent_messages=peer_recent_messages)
    if repeated:
        lines.append(f"[TRÁNH LẶP Ở LƯỢT NÀY]: Không dùng lại các cụm/từ sau: {', '.join(repeated)}")
    if char_key == "char_1":
        lines.append(
            "[XƯNG HÔ BẮT BUỘC]: Không xưng \"muội\"; giữ đúng \"tôi\" hoặc \"Jessica\", "
            "giọng đại tỷ tỷ tự tin, thẳng thắn."
        )
    elif char_key == "char_2":
        lines.append(
            "[GIỌNG ĐIỆU BẮT BUỘC]: Không chêm từ tiếng Anh; giữ giọng dịu dàng, ân cần, "
            "tránh gắt gỏng hay dọa phạt."
        )
    return "\n".join(lines)


def _safe_recent_speaker_messages(speaker: str, limit: int = 4) -> list[str]:
    try:
        return list(get_recent_speaker_messages(speaker, limit=limit))
    except (DB_ERRORS + (OSError, ValueError, TypeError, RuntimeError, AttributeError)) as err:
        _log.info("%s", f"[AI] Không đọc được short_memory của {speaker}: {err}")
        return []


def _safe_recent_messages_for_speakers(speakers: list[str], limit: int = 12) -> list[str]:
    try:
        return list(get_recent_messages_for_speakers(speakers, limit=limit))
    except (DB_ERRORS + (OSError, ValueError, TypeError, RuntimeError, AttributeError)) as err:
        _log.info("%s", f"[AI] Không đọc được short_memory nhóm {speakers}: {err}")
        return []


def _strip_auto_chat_marker(instruction: str) -> tuple[bool, str]:
    raw = instruction or ""
    stripped = raw.lstrip()
    if not stripped.startswith(_AUTO_CHAT_MARKER):
        return False, raw
    return True, stripped[len(_AUTO_CHAT_MARKER):].lstrip()


def _append_prompt_note(payload: Any, note: str) -> Any:
    if not note:
        return payload
    if isinstance(payload, str):
        return f"{payload.rstrip()}\n\n{note}"
    if isinstance(payload, list):
        copied = list(payload)
        if copied and isinstance(copied[0], str):
            copied[0] = f"{copied[0].rstrip()}\n\n{note}"
        else:
            copied.insert(0, note)
        return copied
    return payload


def _repeat_retry_note(
    recent_messages: list[str],
    peer_recent_messages: list[str] | None = None,
) -> str:
    repeated = _find_repeated_terms(recent_messages, peer_recent_messages=peer_recent_messages)
    avoid = f" Các cụm cần tránh: {', '.join(repeated)}." if repeated else ""
    return (
        "[TRÁNH LẶP Ở LƯỢT NÀY]: Câu vừa tạo quá giống một lượt trước của chính bạn hoặc nhân vật kia. "
        f"Hãy nói lại cùng ý bằng cách diễn đạt khác, không dùng lại câu/cụm cũ.{avoid}"
    )

_GUIDE_COHERENCE_NOTE = (
    "Quy tắc chế độ tra cứu hướng dẫn (BẮT BUỘC):\n"
    "1) Trình bày ĐẦY ĐỦ dữ liệu từ phần Tri thức ở trên (tên nhiệm vụ, Bản đồ/Map lớn như Biện Kinh/Hàng Châu/Côn Lôn Hư..., loại & phẩm cấp nếu có, vị trí cụ thể & tọa độ chuẩn dạng (x, y), điều kiện kích hoạt/tiền đề, và cách thực hiện/kết cục) thành gạch đầu dòng rõ ràng — KHÔNG đặt tên map trong ngoặc vuông [...] và KHÔNG bị ép rút gọn thành 1-2 câu.\n"
    "2) MỖI LẦN thành viên hỏi, LUÔN trả lời đầy đủ toàn bộ thông tin trên; TUYỆT ĐỐI KHÔNG lấy lý do 'đã nói rồi / hỏi hoài / tự xem lại' để cắt bớt hoặc bỏ sót cách kích hoạt.\n"
    "3) Chỉ nêu tọa độ (x, y), NPC, kỹ năng và bước làm CÓ THẬT trong phần Tri thức ở trên; KHÔNG tự bịa thêm bước làm hay chiêu thức.\n"
    "4) Giữ đúng xưng hô nữ tính và giọng điệu từng nhân vật ở câu dẫn ngắn, không dùng *...* hay [...]."
)


def _inject_coherence_prompt(payload, is_guide: bool = False):
    if isinstance(payload, str) and payload.strip():
        if is_guide:
            if "Quy tắc chế độ tra cứu hướng dẫn" in payload:
                return payload
            return f"{payload.rstrip()}\n\n{_GUIDE_COHERENCE_NOTE}"
        if "Bộ lọc tự kiểm tra trước khi xuất lời thoại:" in payload:
            return payload
        return f"{payload.rstrip()}\n\n{_COHERENCE_NOTE}"
    return payload


def _prepare_reply_context(
    char_key: str,
    instruction: str,
    is_guide: bool,
    archive_context: str,
    knowledge_context: str,
    media_context: str,
    image_attachments: list[dict] | None,
    is_auto_chat: bool = False,
):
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
    partner_key = "char_2" if char_key == "char_1" else "char_1"
    partner_name = str(chars.get(partner_key, {}).get("name") or "")
    recent_speaker = [] if is_guide else _safe_recent_speaker_messages(char["name"], limit=4)
    recent_peer = (
        _safe_recent_speaker_messages(partner_name, limit=12)
        if (not is_guide and partner_name)
        else []
    )
    recent_both = (
        _safe_recent_messages_for_speakers([char["name"], partner_name], limit=12)
        if (not is_guide and is_auto_chat and partner_name)
        else recent_speaker
    )
    anti_repeat = (
        "" if is_guide else _build_anti_repeat_block(char_key, recent_speaker, peer_recent_messages=recent_peer)
    )
    prompt = (
        f"Lịch sử trò chuyện gần đây:\n{recent_hist}"
        + ("\n\n" + "\n\n".join(extra) if extra else "")
        + (f"\n\n{thinking_ctx}" if thinking_ctx else "")
        + (f"\n\n{anti_repeat}" if anti_repeat else "")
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
    return (
        char,
        pool_entries,
        recent_hist,
        recent_speaker,
        prompt,
        contents_payload,
        gen_params,
        budget,
        recent_both,
    )


_AI_BACKOFF_BASE_SEC = 0.6
_AI_BACKOFF_CAP_SEC = 8.0
_AI_MAX_RETRIES = 3
_TRANSIENT_HINTS = ("503", "502", "500", "unavailable", "deadline", "timeout", "overloaded", "internal")


def _retry_delay(attempt: int, err: Exception) -> float:
    """Exponential backoff + jitter cho lỗi tạm thời; 0 nếu lỗi không nên thử lại."""
    if not any(h in str(err).lower() for h in _TRANSIENT_HINTS):
        return 0.0
    delay = min(_AI_BACKOFF_CAP_SEC, _AI_BACKOFF_BASE_SEC * (2 ** max(0, attempt)))
    return delay * random.uniform(0.8, 1.2)


def _record_ai_metric(latency_ms: float, ok: bool = True) -> None:
    st = get_state()
    st.ai_calls_total += 1
    if ok:
        st.ai_latency_ms_sum += max(0.0, float(latency_ms))
        st.ai_latency_ms_count += 1


def get_ai_metrics() -> dict[str, float | int | bool]:
    """Số liệu cho /metrics (không đụng DB)."""
    st = get_state()
    return {
        "ai_calls_total": st.ai_calls_total,
        "ai_latency_ms_sum": st.ai_latency_ms_sum,
        "ai_latency_ms_count": st.ai_latency_ms_count,
        "ai_circuit_open": st.ai_circuit_open,
    }


def _select_active_pool_entries(pool_entries: list) -> list[tuple[int, int, Any, str]]:
    """Xoay vòng pool key và loại các key đang cooldown (đọc SQLite NGOÀI lock).

    Bản cũ gọi ``get_key_cooldown_until`` (1 truy vấn SQLite) cho từng key **bên trong**
    ``_API_POOL_LOCK`` trên event loop -> mỗi lượt AI chặn toàn bộ bot trong lúc đọc đĩa.
    """
    now_epoch = time.time()
    now_mono = time.monotonic()
    n_pool = max(1, len(pool_entries))
    start_idx = 0
    with _API_POOL_LOCK:
        _st = get_state()
        start_idx = _st.api_rr_cursor % n_pool
        _st.api_rr_cursor = (_st.api_rr_cursor + 1) % n_pool

    rotated = pool_entries[start_idx:] + pool_entries[:start_idx]
    tagged = [(idx, tot, cli, get_key_fingerprint(cli, idx)) for idx, tot, cli in rotated]

    # Prefetch cooldown (SQLite) một lần/key, không giữ lock.
    db_until_map: dict[str, float] = {}
    for _idx, _tot, _cli, fp in tagged:
        if fp not in db_until_map:
            db_until_map[fp] = get_key_cooldown_until(fp)

    active: list[tuple[int, int, Any, str]] = []
    cooling_scores: list[tuple[float, tuple[int, int, Any, str]]] = []
    for item in tagged:
        _, _, cli, fp = item
        ram_until = _API_KEY_COOLDOWN_UNTIL.get(id(cli), 0.0)
        db_until = db_until_map.get(fp, 0.0)
        if (ram_until > now_mono) or (db_until > now_epoch):
            cooling_scores.append((max(db_until - now_epoch, ram_until - now_mono), item))
        else:
            active.append(item)

    with _API_POOL_LOCK:
        st = get_state()
        st.ai_circuit_open = not active
        if not active:
            _log.warning(
                "[AI-BREAKER] Toàn bộ %d API key đang cooldown — tạm dùng key hết hạn sớm nhất",
                len(cooling_scores),
            )
    if not active:
        cooling_scores.sort(key=lambda pair: pair[0])
        active = [pair[1] for pair in cooling_scores]
    return active


def _postprocess_model_output(
    char_key: str,
    raw_out: str,
    recent_hist: str,
    knowledge_context: str,
    archive_context: str,
    media_context: str,
    is_guide: bool,
) -> str:
    mood, thought, public_reply = parse_thought_and_reply(raw_out)
    if thought:
        record_character_thought(char_key, thought, mood)
    cleaned = clean_reply_text(public_reply)
    if not cleaned:
        return ""
    out_txt = normalize_spoken_coordinates(strip_rp_action_markup(clean_awkward_words(cleaned)))
    out_txt = sanitize_hallucinated_coordinates(
        out_txt,
        knowledge_context=knowledge_context,
        archive_context=archive_context,
        media_context=media_context,
        is_guide=is_guide,
    )
    out_txt = strip_repetitive_openers(out_txt, recent_history_text=recent_hist)
    out_txt = clean_character_style(out_txt, recent_history_text=recent_hist)
    out_txt = clean_broken_or_mismatched_emojis(out_txt, char_key)
    return out_txt


def _error_code(err: BaseException) -> int | None:
    """Lấy mã HTTP từ exception Gemini theo thuộc tính có cấu trúc, không đoán qua chuỗi."""
    for attr in ("code", "status_code", "http_status"):
        val = getattr(err, attr, None)
        if isinstance(val, int):
            return val
        if isinstance(val, str) and val.strip().isdigit():
            return int(val.strip())
    args = getattr(err, "args", ())
    if args and isinstance(args[0], int):
        return int(args[0])
    text = str(err)
    # Chỉ nhận số 400/401/403/429/5xx khi nó đứng sau http/status/code — tránh câu văn
    # kiểu "max 400 characters" bị hiểu nhầm thành lỗi 400 và huỷ cả dãy model.
    m = re.search(r"(?:http|status|code)[^0-9]{0,4}([45]\d\d)\b", text, flags=re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


def _classify_gemini_error(err: BaseException) -> str:
    """Phân loại lỗi: ``auth`` | ``quota`` | ``invalid`` | ``transient`` | ``other``."""
    code = _error_code(err)
    if code == 400:
        return "invalid"
    if code in (401, 403):
        return "auth"
    if code == 429:
        return "quota"
    if code is not None and 500 <= code <= 599:
        return "transient"
    low = str(err).lower()
    if "resource_exhausted" in low or "quota" in low or "rate limit" in low:
        return "quota"
    if "api_key_invalid" in low or "invalid api key" in low or "unauthenticated" in low or "permission_denied" in low:
        return "auth"
    if "invalid_argument" in low or "unable to process input image" in low:
        return "invalid"
    if any(h in low for h in _TRANSIENT_HINTS):
        return "transient"
    return "other"


def _handle_gemini_error(err: Exception, char_name: str, gemini_client: Any, key_fp: str, prompt_len: int) -> bool:
    """Xử lý lỗi gọi Gemini. Trả True nếu nên chuyển ngay sang API key kế tiếp."""
    kind = _classify_gemini_error(err)
    if kind == "auth":
        # Ghi cooldown ra ngoài _API_POOL_LOCK: SQLite đồng bộ không được chặn event loop.
        with _API_POOL_LOCK:
            _API_KEY_COOLDOWN_UNTIL[id(gemini_client)] = time.monotonic() + _API_AUTH_COOLDOWN_SEC
        set_key_cooldown(key_fp, _API_AUTH_COOLDOWN_SEC, reason="401/403")
        record_api_usage("reply", ok=False, err_auth=True, input_chars=prompt_len)
        return True
    if kind == "quota":
        with _API_POOL_LOCK:
            _API_KEY_COOLDOWN_UNTIL[id(gemini_client)] = time.monotonic() + _API_COOLDOWN_SEC
        set_key_cooldown(key_fp, _API_COOLDOWN_SEC, reason="429")
        record_api_usage("reply", ok=False, err_429=True, input_chars=prompt_len)
        return True
    if kind == "invalid":
        raise RuntimeError(f"Lỗi 400 INVALID_ARGUMENT từ dữ liệu đầu vào cho {char_name}: {err}") from err
    return False


def _model_cfg_kwargs(char: dict[str, Any], gen_params: dict[str, Any], budget: int) -> dict[str, Any]:
    cfg_kwargs = {
        "system_instruction": char["prompt"],
        "temperature": gen_params["temperature"],
        "max_output_tokens": gen_params["max_output_tokens"],
    }
    if budget > 0 and types is not None and hasattr(types, "ThinkingConfig"):
        cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=budget)
    return cfg_kwargs


def _build_generation_config(cfg_kwargs: dict[str, Any]) -> Any:
    """Tạo ``GenerateContentConfig`` khi có SDK; trả None để test/CLI không SDK vẫn chạy."""
    if types is None:
        return None
    return types.GenerateContentConfig(**cfg_kwargs)


def _generate_once_sync(client: Any, model_name: str, payload: Any, cfg_kwargs: dict[str, Any]) -> Any:
    try:
        return client.models.generate_content(
            model=model_name, contents=payload, config=_build_generation_config(cfg_kwargs)
        )
    except Exception as te:
        # Một số model không hỗ trợ thinking_config: bỏ tham số rồi thử lại đúng 1 lần.
        if "thinking_config" in cfg_kwargs:
            fallback_cfg = {k: v for k, v in cfg_kwargs.items() if k != "thinking_config"}
            return client.models.generate_content(
                model=model_name, contents=payload, config=_build_generation_config(fallback_cfg)
            )
        raise te


async def _generate_once_async(
    client: Any, aio_models: Any, model_name: str, payload: Any, cfg_kwargs: dict[str, Any]
) -> Any:
    try:
        if aio_models is not None and hasattr(aio_models, "generate_content"):
            return await aio_models.generate_content(
                model=model_name, contents=payload, config=_build_generation_config(cfg_kwargs)
            )
        return await asyncio.to_thread(_generate_once_sync, client, model_name, payload, cfg_kwargs)
    except Exception as te:
        if "thinking_config" in cfg_kwargs:
            fallback_cfg = {k: v for k, v in cfg_kwargs.items() if k != "thinking_config"}
            if aio_models is not None and hasattr(aio_models, "generate_content"):
                return await aio_models.generate_content(
                    model=model_name, contents=payload, config=_build_generation_config(fallback_cfg)
                )
            return await asyncio.to_thread(_generate_once_sync, client, model_name, payload, fallback_cfg)
        raise te


async def _attempt_model_async(
    client: Any, model_name: str, payload: Any, cfg_kwargs: dict[str, Any], budget: int = 0
) -> Any:
    """Gọi 1 model với retry CÙNG model cho lỗi tạm thời (tách khỏi vòng fallback model).

    Trước đây ``attempt`` tăng theo từng model nên "retry" thực chất chỉ là nghỉ rồi đổi
    model, còn ``_AI_MAX_RETRIES`` không bao giờ chạm tới. Lỗi 400 dừng ngay (dữ liệu hỏng).
    """
    aio_models = getattr(getattr(client, "aio", None), "models", None)
    last_err: BaseException | None = None
    for attempt in range(_AI_MAX_RETRIES + 1):
        try:
            return await _generate_once_async(client, aio_models, model_name, payload, cfg_kwargs)
        except Exception as exc:
            last_err = exc
            kind = _classify_gemini_error(exc)
            if kind == "invalid":
                raise RuntimeError(f"Lỗi 400 INVALID_ARGUMENT ở model {model_name}: {exc}") from exc
            if kind != "transient" or attempt >= _AI_MAX_RETRIES:
                raise
            delay = _retry_delay(attempt, exc)
            _log.info("[AI-RETRY] %s lỗi tạm thời, chờ %.2fs (lần %d/%d)", model_name, delay, attempt + 1, _AI_MAX_RETRIES)
            await asyncio.sleep(delay)
    if last_err is not None:  # pragma: no cover - vòng lặp luôn return/raise
        raise last_err
    raise RuntimeError(f"Không gọi được model {model_name}")


def _attempt_model_sync(
    client: Any, model_name: str, payload: Any, cfg_kwargs: dict[str, Any], budget: int = 0
) -> Any:
    """Bản đồng bộ của :func:`_attempt_model_async` (dùng cho slash command / to_thread)."""
    last_err: BaseException | None = None
    for attempt in range(_AI_MAX_RETRIES + 1):
        try:
            return _generate_once_sync(client, model_name, payload, cfg_kwargs)
        except Exception as exc:
            last_err = exc
            kind = _classify_gemini_error(exc)
            if kind == "invalid":
                raise RuntimeError(f"Lỗi 400 INVALID_ARGUMENT ở model {model_name}: {exc}") from exc
            if kind != "transient" or attempt >= _AI_MAX_RETRIES:
                raise
            delay = _retry_delay(attempt, exc)
            _log.info("[AI-RETRY] %s lỗi tạm thời, chờ %.2fs (lần %d/%d)", model_name, delay, attempt + 1, _AI_MAX_RETRIES)
            time.sleep(delay)
    if last_err is not None:  # pragma: no cover
        raise last_err
    raise RuntimeError(f"Không gọi được model {model_name}")


# ==============================================================================
# LỚP 2/3 CHỐNG LẶP AUTO-CHAT (mặc định TẮT — bật bằng biến môi trường)
# ==============================================================================
_AUTOCHAT_SEMANTIC_FLAG = "AUTOCHAT_SEMANTIC_DEDUP"
_AUTOCHAT_LLM_JUDGE_FLAG = "AUTOCHAT_LLM_JUDGE_DEDUP"
_AUTOCHAT_EMBED_MODEL = os.getenv("AUTOCHAT_EMBED_MODEL", "gemini-embedding-001").strip() or "gemini-embedding-001"
_AUTOCHAT_EMBED_DIM = 768
_AUTOCHAT_EMBED_TTL_HOURS_ENV = "AUTOCHAT_EMBED_CACHE_TTL_HOURS"
_AUTOCHAT_EMBED_DEFAULT_TTL_HOURS = 72.0
_AUTOCHAT_EMBED_TIMEOUT_SEC = 8.0
_AUTOCHAT_JUDGE_TIMEOUT_SEC = 8.0
_AUTOCHAT_COSINE_THRESHOLD = 0.82
_AUTOCHAT_SUSPICION_LOW = 0.35
_AUTOCHAT_SUSPICION_HIGH = 0.55
_AUTOCHAT_JUDGE_MAX_TOKENS = 8
_AUTOCHAT_JUDGE_PROMPT = (
    "Câu mới sau có lặp lại ý chính hoặc mô-típ của các câu gần đây không? "
    "Chỉ trả lời đúng 1 từ: CO hoặc KHONG."
)
_AUTOCHAT_SEMANTIC_RETRY_NOTE = (
    "[TRÁNH LẶP Ý Ở LƯỢT NÀY]: Câu vừa tạo trùng ý với một câu gần đây. "
    "Hãy nói một ý khác hoặc diễn đạt theo góc mới, không lặp mô-típ cũ."
)
_AUTOCHAT_JUDGE_RETRY_NOTE = (
    "[TRÁNH LẶP Ý Ở LƯỢT NÀY]: Câu vừa tạo bị đánh giá là lặp ý chính/mô-típ gần đây. "
    "Hãy nói một câu khác hẳn về nội dung, không lặp lại ý cũ."
)


def _env_flag_enabled(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def is_autochat_semantic_dedup_enabled() -> bool:
    return _env_flag_enabled(_AUTOCHAT_SEMANTIC_FLAG)


def is_autochat_llm_judge_enabled() -> bool:
    return _env_flag_enabled(_AUTOCHAT_LLM_JUDGE_FLAG)


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(float(a) * float(b) for a, b in zip(vec_a, vec_b))
    norm_a = sum(float(a) * float(a) for a in vec_a) ** 0.5
    norm_b = sum(float(b) * float(b) for b in vec_b) ** 0.5
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def is_autochat_suspicion_zone(score: float) -> bool:
    return _AUTOCHAT_SUSPICION_LOW <= float(score) < _AUTOCHAT_SUSPICION_HIGH


def _embedding_cache_key(text: str, model: str) -> str:
    norm = re.sub(r"\s+", " ", (text or "").strip().lower())
    return hashlib.sha256(f"{model}:{norm}".encode("utf-8")).hexdigest()


def _autochat_embed_ttl_sec() -> float:
    """TTL (giây) của cache embedding auto-chat; 0 = tắt tự xóa, giá trị lỗi/âm về mặc định 72 giờ."""
    raw = os.getenv(_AUTOCHAT_EMBED_TTL_HOURS_ENV, "72")
    try:
        hours = float(raw)
    except (TypeError, ValueError):
        hours = _AUTOCHAT_EMBED_DEFAULT_TTL_HOURS
    if not math.isfinite(hours) or hours < 0:
        hours = _AUTOCHAT_EMBED_DEFAULT_TTL_HOURS
    return hours * 3600.0


def _load_cached_embedding(text: str, model: str) -> list[float] | None:
    key = _embedding_cache_key(text, model)
    try:
        ttl_sec = _autochat_embed_ttl_sec()
        with _DB_LOCK:
            with _connect() as conn:
                if ttl_sec > 0:
                    row = conn.execute(
                        "SELECT vector_json FROM autochat_embedding_cache "
                        "WHERE text_hash = ? AND created_ts >= ?",
                        (key, time.time() - ttl_sec),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT vector_json FROM autochat_embedding_cache WHERE text_hash = ?",
                        (key,),
                    ).fetchone()
        if row is not None:
            raw = json.loads(str(row[0] or "[]"))
            if isinstance(raw, list) and raw and len(raw) <= _AUTOCHAT_EMBED_DIM:
                return [float(x) for x in raw]
    except (DB_ERRORS + JSON_ERRORS + (TypeError, ValueError)):
        return None
    return None


def purge_legacy_embedding_cache() -> int:
    """Xóa các dòng cache embedding cũ quá khổ (vd: 3072 chiều của gemini-embedding-001 mặc định).

    Cache chỉ nên giữ vector tối đa ``_AUTOCHAT_EMBED_DIM`` chiều (768) để dung lượng
    DB không phình lên hàng chục MB. Trả về số dòng đã xóa.
    """
    try:
        with _DB_LOCK:
            with _connect() as conn:
                cur = conn.execute(
                    "DELETE FROM autochat_embedding_cache "
                    "WHERE NOT json_valid(vector_json) OR json_array_length(vector_json) > ?",
                    (_AUTOCHAT_EMBED_DIM,),
                )
                conn.commit()
                return int(cur.rowcount or 0)
    except (DB_ERRORS + JSON_ERRORS + (TypeError, ValueError)) as err:
        _log.debug("[AUTOCHAT-DEDUP] Không dọn được embedding cache cũ: %s", err)
        return 0


def _store_cached_embedding(text: str, model: str, vector: list[float]) -> None:
    key = _embedding_cache_key(text, model)
    try:
        if len(vector) > _AUTOCHAT_EMBED_DIM:
            _log.debug("[AUTOCHAT-DEDUP] Bỏ qua cache embedding %d chiều (giới hạn %d)", len(vector), _AUTOCHAT_EMBED_DIM)
            return
        payload = json.dumps([float(x) for x in vector], separators=(",", ":"))
        now_ts = time.time()
        ttl_sec = _autochat_embed_ttl_sec()
        with _DB_LOCK:
            with _connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO autochat_embedding_cache
                        (text_hash, vector_json, model, created_ts)
                    VALUES (?, ?, ?, ?)
                    """,
                    (key, payload, model, now_ts),
                )
                if ttl_sec > 0:
                    conn.execute(
                        "DELETE FROM autochat_embedding_cache WHERE created_ts < ?",
                        (now_ts - ttl_sec,),
                    )
                conn.commit()
        purge_legacy_embedding_cache()
    except (DB_ERRORS + JSON_ERRORS + (TypeError, ValueError)) as err:
        _log.debug("[AUTOCHAT-DEDUP] Không lưu được embedding cache: %s", err)


def _extract_embedding_vector(resp: Any) -> list[float]:
    embeddings = getattr(resp, "embeddings", None)
    if embeddings is None and isinstance(resp, dict):
        embeddings = resp.get("embeddings")
    if embeddings:
        first = embeddings[0]
        values = getattr(first, "values", None)
        if values is None and isinstance(first, dict):
            values = first.get("values")
        if values:
            return [float(v) for v in values]
    single = getattr(resp, "embedding", None)
    if single is None and isinstance(resp, dict):
        single = resp.get("embedding")
    values = getattr(single, "values", None)
    if values is None and isinstance(single, dict):
        values = single.get("values")
    if values:
        return [float(v) for v in values]
    return []


def _embed_content_config() -> Any:
    """Config xin vector 768 chiều; trả None nếu SDK cũ không hỗ trợ."""
    if types is None:
        return None
    cfg_cls = getattr(types, "EmbedContentConfig", None)
    if cfg_cls is None:
        return None
    try:
        return cfg_cls(output_dimensionality=_AUTOCHAT_EMBED_DIM)
    except TypeError:
        return None


def _embed_text_sync(client: Any, model: str, text: str) -> list[float]:
    models_obj = getattr(client, "models", None)
    embed_fn = getattr(models_obj, "embed_content", None)
    if not callable(embed_fn):
        raise RuntimeError("Client Gemini không hỗ trợ embed_content.")
    cfg = _embed_content_config()
    if cfg is not None:
        try:
            return _extract_embedding_vector(embed_fn(model=model, contents=text, config=cfg))
        except (TypeError, AttributeError) as cfg_err:
            _log.debug("[AUTOCHAT-DEDUP] embed_content không nhận config chiều: %s", cfg_err)
    return _extract_embedding_vector(embed_fn(model=model, contents=text))


async def _embed_text_async(client: Any, model: str, text: str) -> list[float]:
    aio_models = getattr(getattr(client, "aio", None), "models", None)
    embed_fn = getattr(aio_models, "embed_content", None)
    if callable(embed_fn):
        cfg = _embed_content_config()
        if cfg is not None:
            try:
                resp = await embed_fn(model=model, contents=text, config=cfg)
                return _extract_embedding_vector(resp)
            except (TypeError, AttributeError) as cfg_err:
                _log.debug("[AUTOCHAT-DEDUP] embed_content async không nhận config chiều: %s", cfg_err)
        resp = await embed_fn(model=model, contents=text)
        return _extract_embedding_vector(resp)
    return await asyncio.to_thread(_embed_text_sync, client, model, text)


async def _embed_text_with_timeout(text: str, model: str) -> list[float]:
    clients = [c for _i, _t, c in get_cached_gemini_clients() if c is not None]
    if not clients:
        raise RuntimeError("Chưa cấu hình GEMINI_API_KEY cho embedding.")
    return await asyncio.wait_for(
        _embed_text_async(clients[0], model, text),
        timeout=_AUTOCHAT_EMBED_TIMEOUT_SEC,
    )


async def _autochat_semantic_duplicate(
    candidate: str,
    recent_texts: list[str],
    threshold: float = _AUTOCHAT_COSINE_THRESHOLD,
) -> tuple[bool, bool]:
    """Lớp 2: trả (trùng ngữ nghĩa?, đã kiểm thành công?). Lỗi/timeout -> fail-open (False, False)."""
    try:
        limit = float(threshold)
    except (TypeError, ValueError):
        limit = _AUTOCHAT_COSINE_THRESHOLD
    texts = [str(t).strip() for t in (recent_texts or []) if str(t).strip()]
    if not texts:
        return False, True
    model = _AUTOCHAT_EMBED_MODEL
    try:
        cand_vec = _load_cached_embedding(candidate, model)
        if cand_vec is None:
            cand_vec = await _embed_text_with_timeout(candidate, model)
            if not cand_vec:
                return False, False
            _store_cached_embedding(candidate, model, cand_vec)
        for recent in texts:
            vec = _load_cached_embedding(recent, model)
            if vec is None:
                vec = await _embed_text_with_timeout(recent, model)
                if not vec:
                    return False, False
                _store_cached_embedding(recent, model, vec)
            if cosine_similarity(cand_vec, vec) >= limit:
                return True, True
    except AI_ERRORS as err:
        _log.info("%s", f"[AUTOCHAT-DEDUP] Embedding lỗi, bỏ qua (fail-open): {err}")
        return False, False
    return False, True


def _parse_judge_verdict(raw: str) -> bool:
    norm = re.sub(r"[^A-Za-zÀ-ỹ]", "", (raw or "").strip().upper())
    norm = norm.replace("Ó", "O")
    return norm.startswith("CO")


async def _autochat_llm_judge_duplicate(candidate: str, recent_texts: list[str]) -> bool:
    """Lớp 3: hỏi nhanh Gemini (tối đa 8 token) xem câu mới có lặp ý không; lỗi -> fail-open."""
    texts = [str(t).strip() for t in (recent_texts or []) if str(t).strip()][-8:]
    cand = str(candidate or "").strip()
    if not texts or not cand:
        return False
    clients = [c for _i, _t, c in get_cached_gemini_clients() if c is not None]
    if not clients:
        return False
    model_name = FALLBACK_MODELS[0] if FALLBACK_MODELS else "gemini-3.5-flash-lite"
    recent_block = "\n".join(f"- {t}" for t in texts)
    payload = (
        "Các câu gần đây:\n"
        f"{recent_block}\n\n"
        f"Câu mới: {cand}\n\n"
        f"{_AUTOCHAT_JUDGE_PROMPT}"
    )
    cfg_kwargs = {"max_output_tokens": _AUTOCHAT_JUDGE_MAX_TOKENS, "temperature": 0.0}
    client = clients[0]
    aio_models = getattr(getattr(client, "aio", None), "models", None)
    try:
        resp = await asyncio.wait_for(
            _generate_once_async(client, aio_models, model_name, payload, cfg_kwargs),
            timeout=_AUTOCHAT_JUDGE_TIMEOUT_SEC,
        )
        return _parse_judge_verdict(str(getattr(resp, "text", None) or ""))
    except AI_ERRORS as err:
        _log.info("%s", f"[AUTOCHAT-DEDUP] LLM judge lỗi, bỏ qua (fail-open): {err}")
        return False


async def _autochat_extra_dedup_note(candidate: str, recent_texts: list[str]) -> str:
    """Chạy Lớp 2/3 (nếu bật) cho câu auto-chat; trả ghi chú sinh lại hoặc chuỗi rỗng."""
    semantic_checked = False
    semantic_ok = False
    if is_autochat_semantic_dedup_enabled():
        semantic_checked = True
        is_dup, semantic_ok = await _autochat_semantic_duplicate(candidate, recent_texts)
        if is_dup:
            return _AUTOCHAT_SEMANTIC_RETRY_NOTE
    if (not semantic_checked or not semantic_ok) and is_autochat_llm_judge_enabled():
        score = max_similarity_to_recent(candidate, recent_texts)
        if is_autochat_suspicion_zone(score):
            if await _autochat_llm_judge_duplicate(candidate, recent_texts):
                return _AUTOCHAT_JUDGE_RETRY_NOTE
    return ""


async def generate_reply_async(
    char_key: str,
    instruction: str,
    is_guide: bool = False,
    archive_context: str = "",
    knowledge_context: str = "",
    media_context: str = "",
    image_attachments: list[dict] | None = None,
    target_channel_id: int | str | None = None,
) -> str:
    """Tạo phản hồi bất đồng bộ bằng native client.aio (có cache ngắn, cooldown SQLite và giới hạn token/ngày theo kênh)."""
    is_auto_chat, instruction = _strip_auto_chat_marker(instruction)
    allowed, used_tok, lim_tok = check_channel_token_budget(target_channel_id)
    if not allowed:
        raise RuntimeError(f"Kênh {target_channel_id} đã đạt giới hạn token/ngày ({used_tok}/{lim_tok}).")

    cache_key = ""
    if not image_attachments and not is_auto_chat:
        cache_key = build_reply_cache_key(char_key, instruction, is_guide, knowledge_context, archive_context, media_context)
        cached = get_cached_reply(cache_key)
        if cached:
            return cached

    (
        char,
        pool_entries,
        recent_hist,
        recent_speaker,
        prompt,
        contents_payload,
        gen_params,
        budget,
        recent_both,
    ) = _prepare_reply_context(
        char_key, instruction, is_guide, archive_context, knowledge_context, media_context, image_attachments, is_auto_chat
    )
    active_entries = _select_active_pool_entries(pool_entries)

    last_err = None
    for _k_idx, _k_tot, gemini_client, key_fp in active_entries:
        if gemini_client is None:
            continue
        for model_name in FALLBACK_MODELS:
            started = time.monotonic()
            out_txt = ""
            try:
                cfg_kwargs = _model_cfg_kwargs(char, gen_params, budget)
                resp = await _attempt_model_async(gemini_client, model_name, contents_payload, cfg_kwargs, budget)
                raw_out = getattr(resp, "text", None) or ""
                out_txt = _postprocess_model_output(
                    char_key, raw_out, recent_hist, knowledge_context, archive_context, media_context, is_guide
                )
                if out_txt and not is_guide:
                    recent_check = recent_both if is_auto_chat else recent_speaker
                    regen_note = ""
                    if is_too_similar_to_recent(out_txt, recent_check):
                        # Chat thường: nhắc tránh lặp rồi tái sinh đúng 1 lần. Không chặn/cắt nội dung.
                        regen_note = _repeat_retry_note(recent_speaker)
                    elif is_auto_chat:
                        regen_note = await _autochat_extra_dedup_note(out_txt, recent_check)
                    if regen_note:
                        retry_payload = _append_prompt_note(contents_payload, regen_note)
                        retry_resp = await _attempt_model_async(
                            gemini_client, model_name, retry_payload, cfg_kwargs, budget
                        )
                        retry_raw = getattr(retry_resp, "text", None) or ""
                        retry_out = _postprocess_model_output(
                            char_key,
                            retry_raw,
                            recent_hist,
                            knowledge_context,
                            archive_context,
                            media_context,
                            is_guide,
                        )
                        if retry_out:
                            out_txt = retry_out
                if out_txt:
                    _record_ai_metric((time.monotonic() - started) * 1000.0)
                    record_api_usage("reply", ok=True, input_chars=len(prompt or ""), output_chars=len(out_txt))
                    record_channel_token_usage(target_channel_id, estimate_tokens(prompt) + estimate_tokens(out_txt))
                    if cache_key:
                        set_cached_reply(cache_key, char_key, out_txt)
                    return out_txt
            except Exception as e:
                last_err = e
                # Lượt tái sinh lỗi sau khi đã có câu đầu: giữ câu đầu thay vì mất cả phản hồi.
                if out_txt:
                    _log.info("%s", f"[AI-ANTI-REPEAT] Giữ câu đầu cho {char['name']}: {e}")
                    _record_ai_metric((time.monotonic() - started) * 1000.0)
                    record_api_usage("reply", ok=True, input_chars=len(prompt or ""), output_chars=len(out_txt))
                    record_channel_token_usage(target_channel_id, estimate_tokens(prompt) + estimate_tokens(out_txt))
                    if cache_key:
                        set_cached_reply(cache_key, char_key, out_txt)
                    return out_txt
                # 401/403/429 -> xoay key; 400 -> dừng cả dãy (dữ liệu đầu vào hỏng);
                # lỗi khác -> thử model kế tiếp, không retry trùng.
                if _handle_gemini_error(e, char["name"], gemini_client, key_fp, len(prompt or "")):
                    break
                continue
    raise RuntimeError(f"Tất cả model thất bại cho {char['name']}: {last_err}")


def generate_reply_sync(
    char_key: str,
    instruction: str,
    is_guide: bool = False,
    archive_context: str = "",
    knowledge_context: str = "",
    media_context: str = "",
    image_attachments: list[dict] | None = None,
    target_channel_id: int | str | None = None,
) -> str:
    is_auto_chat, instruction = _strip_auto_chat_marker(instruction)
    allowed, used_tok, lim_tok = check_channel_token_budget(target_channel_id)
    if not allowed:
        raise RuntimeError(f"Kênh {target_channel_id} đã đạt giới hạn token/ngày ({used_tok}/{lim_tok}).")

    cache_key = ""
    if not image_attachments and not is_auto_chat:
        cache_key = build_reply_cache_key(char_key, instruction, is_guide, knowledge_context, archive_context, media_context)
        cached = get_cached_reply(cache_key)
        if cached:
            return cached

    (
        char,
        pool_entries,
        recent_hist,
        recent_speaker,
        prompt,
        contents_payload,
        gen_params,
        budget,
        recent_both,
    ) = _prepare_reply_context(
        char_key, instruction, is_guide, archive_context, knowledge_context, media_context, image_attachments, is_auto_chat
    )
    active_entries = _select_active_pool_entries(pool_entries)

    last_err = None
    for _k_idx, _k_tot, gemini_client, key_fp in active_entries:
        if gemini_client is None:
            continue
        for model_name in FALLBACK_MODELS:
            started = time.monotonic()
            out_txt = ""
            try:
                cfg_kwargs = _model_cfg_kwargs(char, gen_params, budget)
                resp = _attempt_model_sync(gemini_client, model_name, contents_payload, cfg_kwargs, budget)
                raw_out = getattr(resp, "text", None) or ""
                out_txt = _postprocess_model_output(
                    char_key, raw_out, recent_hist, knowledge_context, archive_context, media_context, is_guide
                )
                if out_txt and not is_guide:
                    recent_check = recent_both if is_auto_chat else recent_speaker
                    if is_too_similar_to_recent(out_txt, recent_check):
                        retry_payload = _append_prompt_note(contents_payload, _repeat_retry_note(recent_speaker))
                        retry_resp = _attempt_model_sync(gemini_client, model_name, retry_payload, cfg_kwargs, budget)
                        retry_raw = getattr(retry_resp, "text", None) or ""
                        retry_out = _postprocess_model_output(
                            char_key,
                            retry_raw,
                            recent_hist,
                            knowledge_context,
                            archive_context,
                            media_context,
                            is_guide,
                        )
                        if retry_out:
                            out_txt = retry_out
                if out_txt:
                    _record_ai_metric((time.monotonic() - started) * 1000.0)
                    record_api_usage("reply", ok=True, input_chars=len(prompt or ""), output_chars=len(out_txt))
                    record_channel_token_usage(target_channel_id, estimate_tokens(prompt) + estimate_tokens(out_txt))
                    if cache_key:
                        set_cached_reply(cache_key, char_key, out_txt)
                    return out_txt
            except Exception as e:
                last_err = e
                if out_txt:
                    _log.info("%s", f"[AI-ANTI-REPEAT] Giữ câu đầu cho {char['name']}: {e}")
                    _record_ai_metric((time.monotonic() - started) * 1000.0)
                    record_api_usage("reply", ok=True, input_chars=len(prompt or ""), output_chars=len(out_txt))
                    record_channel_token_usage(target_channel_id, estimate_tokens(prompt) + estimate_tokens(out_txt))
                    if cache_key:
                        set_cached_reply(cache_key, char_key, out_txt)
                    return out_txt
                if _handle_gemini_error(e, char["name"], gemini_client, key_fp, len(prompt or "")):
                    break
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
        reply = await generate_reply_async(
            char_key,
            instruction,
            is_guide,
            archive_context,
            knowledge_context,
            media_context,
            image_attachments,
            target_channel_id=target_channel_id,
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
    """Trả về số key đang tạm nghỉ (cooldown) theo trạng thái SQLite (ưu tiên) và RAM."""
    now_mono = time.monotonic()
    ram_cooling = sum(1 for ts in _API_KEY_COOLDOWN_UNTIL.values() if ts > now_mono)
    db_cooling = get_cooling_key_count()
    cooling = max(ram_cooling, db_cooling)
    tot = max(int(total_keys), cooling)
    return {"total": tot, "cooling": cooling, "healthy": max(0, tot - cooling)}


from shared.runtime_hooks import register_ai_hooks as _register_ai_hooks  # noqa: E402

_register_ai_hooks(
    generate_reply_sync=generate_reply_sync,
    get_last_spoken_char_key=get_last_spoken_char_key,
    send_webhook=send_webhook,
    speak_as=speak_as,
)
