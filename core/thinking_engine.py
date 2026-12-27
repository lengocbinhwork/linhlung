import re
from typing import Any

from core.memory_engine import append_character_thought, format_character_thoughts

_TAG_MOOD_RE = re.compile(r"\[TRANG_THAI\](.*?)\[/TRANG_THAI\]", re.IGNORECASE | re.DOTALL)
_TAG_THOUGHT_RE = re.compile(r"\[NOI_TAM\](.*?)\[/NOI_TAM\]", re.IGNORECASE | re.DOTALL)
_TAG_REPLY_RE = re.compile(r"\[TRA_LOI\](.*?)\[/TRA_LOI\]", re.IGNORECASE | re.DOTALL)


def build_thinking_context(char_key: str, char_cfg: dict[str, Any]) -> str:
    if not char_cfg.get("independent_thinking", True):
        return ""
    thought_style = str(char_cfg.get("thought_style") or "").strip()
    past_thoughts = format_character_thoughts(char_key, limit=5)

    parts: list[str] = []
    if thought_style:
        parts.append(f"[GÓC NHÌN NỘI TÂM RIÊNG]: {thought_style}")
    if past_thoughts:
        parts.append(f"[DÒNG SUY NGHĨ GẦN ĐÂY CỦA RIÊNG BẠN (BÍ MẬT)]:\n{past_thoughts}")
    parts.append(
        "[ĐỊNH DẠNG SUY NGHĨ ĐỘC LẬP 1 LƯỢT]:\n"
        "Hãy suy nghĩ thầm kín theo đúng tính cách riêng trước khi nói. Xuất kết quả theo đúng 3 thẻ sau:\n"
        "[TRANG_THAI]1-3 từ tâm trạng hiện tại[/TRANG_THAI]\n"
        "[NOI_TAM]1-2 câu suy nghĩ nội tâm riêng tư của bạn (không nói thẳng ra ngoài)[/NOI_TAM]\n"
        "[TRA_LOI]Lời thoại công khai gửi lên kênh chat[/TRA_LOI]"
    )
    return "\n\n".join(parts)


def parse_thought_and_reply(raw_text: str) -> tuple[str, str, str]:
    txt = (raw_text or "").strip()
    if not txt:
        return ("", "", "")

    m_mood = _TAG_MOOD_RE.search(txt)
    m_thought = _TAG_THOUGHT_RE.search(txt)
    m_reply = _TAG_REPLY_RE.search(txt)

    mood = re.sub(r"\s+", " ", m_mood.group(1)).strip()[:40] if m_mood else ""
    thought = re.sub(r"\s+", " ", m_thought.group(1)).strip()[:320] if m_thought else ""

    if m_reply:
        public_reply = m_reply.group(1).strip()
    else:
        stripped = _TAG_MOOD_RE.sub("", txt)
        stripped = _TAG_THOUGHT_RE.sub("", stripped)
        stripped = re.sub(r"\[/?TRA_LOI\]", "", stripped, flags=re.IGNORECASE).strip()
        public_reply = stripped or txt

    return (mood, thought, public_reply)


def build_generation_params(
    char_cfg: dict[str, Any],
    is_guide: bool,
    archive_context: str,
    media_context: str,
    instruction: str,
) -> dict[str, Any]:
    has_heavy_ctx = bool(is_guide or archive_context or media_context)
    base_temp = float(char_cfg.get("temperature", 0.85))
    guide_temp = float(char_cfg.get("guide_temperature", 0.7))
    temperature = guide_temp if has_heavy_ctx else base_temp

    base_budget = int(char_cfg.get("thinking_budget", 0) or 0)
    guide_budget = int(char_cfg.get("guide_thinking_budget", 512) or 0)
    thinking_budget = guide_budget if has_heavy_ctx else base_budget

    inst_low = (instruction or "").lower()
    if is_guide and any(k in inst_low for k in ("liệt kê đầy đủ", "băng quỳnh", "kỳ ngộ", "nhân gian", "danh sách", "toàn bộ", "tất cả")):
        max_tok = 8192
    elif has_heavy_ctx:
        max_tok = 750
    elif char_cfg.get("independent_thinking", True):
        max_tok = 320
    else:
        max_tok = 180

    # Với model "thinking", ngân sách suy nghĩ được trích từ max_output_tokens.
    # Nếu budget >= cap thì phần trả lời công khai gần như bằng 0 (resp.text rỗng),
    # khiến vòng lặp model coi như thất bại và đốt sạch dãy fallback.
    thinking_budget = max(0, thinking_budget)
    if thinking_budget:
        max_tok = max(max_tok, thinking_budget + 512)

    return {
        "temperature": temperature,
        "max_output_tokens": max_tok,
        "thinking_budget": thinking_budget,
    }


def record_character_thought(char_key: str, thought: str, mood: str = "") -> bool:
    if not (thought or "").strip():
        return False
    return append_character_thought(char_key, thought, mood, max_keep=25)
