"""Dịch vụ tra cứu dùng chung cho slash command **và** bảng Tra Cứu (Persistent View).

Mọi nội dung tra cứu (lịch sự kiện, kho tri thức, Kỳ Ngộ/Nhân Gian/Thành Tựu…,
bảng xếp hạng, cổ phiếu, việc làm, hỏi AI) được soạn ở đây để:

* slash command cũ (``/su_kien``, ``/hoi_ai``, ``/chungkhoan`` …) và
* bảng Tra Cứu mới (``core/lookup_hub_panel.py``)

dùng **cùng một nguồn dữ liệu**, không nhân bản logic. Module này không tạo View,
không gửi tin nhắn — chỉ trả embed/text/payload thuần.
"""
from __future__ import annotations

import json
import os
import random
import re
from dataclasses import dataclass
from typing import Any

from core.config import (
    DATA_DIR,
    MAX_KNOWLEDGE_ITEMS,
    get_characters_config,
    get_events_data,
)
from core.ai_engine import generate_reply_sync
from core.memory_engine import format_relevant_knowledge, list_knowledge, search_historical_context
from services.fts_search import search_fts
from shared.errors import JSON_ERRORS, UI_ERRORS
from shared.logger_setup import get_logger

try:  # pragma: no cover - môi trường tối giản không có discord.py
    import discord
except ImportError:  # pragma: no cover
    discord = None  # type: ignore[assignment]

_log = get_logger("lookup_service")

#: Số dòng tối đa của một trang kết quả.
PAGE_MAX_LINES = 12
#: Số ký tự tối đa cho phần mô tả một bản đồ.
DETAIL_MAX_CHARS = 1600
#: Hậu tố ``| Bí danh: ...`` do FTS5 ghép vào content — không hiển thị cho người dùng.
_ALIAS_TAIL_RE = re.compile(r"(?is)\s*(?:\||;|•|\n)\s*b[íi]\s*danh\s*:.*\Z")


# ==============================================================================
# 1. DANH MỤC TRA CỨU
# ==============================================================================
@dataclass(frozen=True)
class LookupCategory:
    """Một nhóm dữ liệu tra cứu (thư mục JSON + nguồn FTS tương ứng)."""

    key: str
    label: str
    emoji: str
    folder: str
    fts_source: tuple[str, ...] = ()
    context: str = ""
    color: int = 0x5865F2
    #: Với nhóm không có thư mục JSON: từ khóa tra kho tri thức theo chủ đề.
    topic: str = ""


LOOKUP_CATEGORIES: tuple[LookupCategory, ...] = (
    LookupCategory("ky_ngo", "Kỳ Ngộ", "🧭", "ky_ngo", ("ky_ngo",), "ky_ngo", 0x5865F2),
    LookupCategory("nhan_gian", "Nhân Gian", "🏯", "nhan_gian", ("nhan_gian",), "nhan_gian", 0xD97706),
    LookupCategory(
        "thanh_tuu", "Thành Tựu", "🏅", "thanh_tuu", ("thanh_tuu",), "thanh_tuu", 0xF59E0B, topic="thành tựu"
    ),
    LookupCategory(
        "tham_hiem", "Thám Hiểm", "🗺️", "tham_hiem", ("tham_hiem",), "tham_hiem", 0x10B981, topic="thám hiểm"
    ),
    LookupCategory(
        "cot_truyen", "Cốt Truyện", "📜", "cot_truyen", ("cot_truyen",), "cot_truyen", 0x8B5CF6, topic="cốt truyện"
    ),
    LookupCategory(
        "dau_chan", "Dấu Chân", "👣", "dau_chan", ("dau_chan",), "dau_chan", 0x0EA5E9, topic="dấu chân"
    ),
    LookupCategory(
        "phong_vat", "Phong Vật", "❄️", "phong_vat", ("phong_vat",), "phong_vat", 0x38BDF8, topic="phong vật"
    ),
    LookupCategory(
        "nghe_nghiep", "Nghề Nghiệp", "🎣", "nghe_nghiep", ("nghe_nghiep",), "nghe_nghiep", 0x84CC16,
        topic="nghề nghiệp",
    ),
)

#: Nhóm ảo chỉ dùng để tra FTS nguồn ``knowledge`` (không hiện thành nút).
KNOWLEDGE_CATEGORY = LookupCategory("knowledge", "Kho tri thức", "📚", "", ("knowledge",), "", 0x5865F2)

LOOKUP_CATEGORY_MAP: dict[str, LookupCategory] = {c.key: c for c in LOOKUP_CATEGORIES}
LOOKUP_CATEGORY_MAP[KNOWLEDGE_CATEGORY.key] = KNOWLEDGE_CATEGORY


def get_category(kind: str) -> LookupCategory | None:
    """Tra category theo khóa (không phân biệt hoa thường)."""
    return LOOKUP_CATEGORY_MAP.get(str(kind or "").strip().lower())


def map_categories() -> tuple[LookupCategory, ...]:
    """Các nhóm **có thư mục JSON** (cả 8 mục: Kỳ Ngộ, Nhân Gian, Thành Tựu…)."""
    return tuple(c for c in LOOKUP_CATEGORIES if c.folder)


def topic_categories() -> tuple[LookupCategory, ...]:
    """Các nhóm có **chủ đề dự phòng** khi thư mục JSON còn rỗng."""
    return tuple(c for c in LOOKUP_CATEGORIES if c.topic)


def strip_vn_accents(text: Any) -> str:
    """Bỏ dấu tiếng Việt để so khớp tên bản đồ linh hoạt."""
    import unicodedata

    raw = unicodedata.normalize("NFD", str(text or ""))
    no_marks = "".join(ch for ch in raw if unicodedata.category(ch) != "Mn")
    return no_marks.replace("đ", "d").replace("Đ", "D").lower()


def normalize_phrase(text: Any) -> str:
    """Chuẩn hoá cụm từ: bỏ dấu, gộp khoảng trắng, viết thường."""
    return re.sub(r"\s+", " ", strip_vn_accents(text)).strip()


def contains_phrase(haystack: Any, phrase: Any) -> bool:
    """``True`` nếu ``phrase`` xuất hiện nguyên cụm (không phân biệt hoa thường/dấu).

    Dùng ranh giới từ để ``thành tựu`` không khớp nhầm ``thành tựuXYZ`` và ngược lại.
    """
    needle = normalize_phrase(phrase)
    if not needle:
        return False
    hay = normalize_phrase(haystack)
    if needle not in hay:
        return False
    return re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", hay) is not None


def strip_alias_tail(text: Any) -> str:
    """Bỏ đuôi ``| Bí danh: ...`` (nếu có) khỏi nội dung FTS trước khi hiển thị."""
    return _ALIAS_TAIL_RE.sub("", str(text or "")).strip()


# ==============================================================================
# 2. ĐỌC DỮ LIỆU BẢN ĐỒ TỪ data/<folder>/*.json
# ==============================================================================
def category_dir(category: LookupCategory) -> str:
    return os.path.join(DATA_DIR, category.folder)


def _load_json_file(path: str) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except JSON_ERRORS as err:
        _log.info("%s", f"[LOOKUP] Bỏ qua tệp hỏng {path}: {err}")
        return None


def _records_from_file(raw: Any, fallback: str) -> list[dict[str, Any]]:
    """Chuẩn hoá JSON bản đồ thành list record.

    Mỗi tệp thường là ``{"map": "...", "aliases": [...], "quests": [...]}`` → **một**
    record (không tách từng nhiệm vụ). Vẫn hỗ trợ list record hoặc dict bọc list.
    """
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if isinstance(raw, dict):
        if "quests" in raw or "map" in raw:
            return [raw]
        for key in ("items", "entries", "maps", "data"):
            val = raw.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
        return [raw]
    return []


def _record_map_name(record: dict[str, Any], fallback: str) -> str:
    for key in ("map", "ban_do", "khu_vuc", "title", "name"):
        val = str(record.get(key) or "").strip()
        if val:
            return val
    return fallback


def _record_aliases(record: dict[str, Any]) -> list[str]:
    raw = record.get("aliases") or record.get("alias") or []
    if isinstance(raw, str):
        raw = [raw]
    return [str(a).strip() for a in raw if str(a).strip()]


def _load_map_records(category: LookupCategory) -> list[tuple[dict[str, Any], str]]:
    """Đọc toàn bộ record trong thư mục của nhóm (kèm tên dự phòng từ tên tệp)."""
    folder = category_dir(category)
    out: list[tuple[dict[str, Any], str]] = []
    if not folder or not os.path.isdir(folder):
        return out
    try:
        files = sorted(f for f in os.listdir(folder) if f.lower().endswith(".json"))
    except OSError as err:  # pragma: no cover - quyền đọc lạ
        _log.info("%s", f"[LOOKUP] Không đọc được thư mục {folder}: {err}")
        return out
    for fname in files:
        raw = _load_json_file(os.path.join(folder, fname))
        if raw is None:
            continue
        fallback = os.path.splitext(fname)[0].replace("_", " ").title()
        for record in _records_from_file(raw, fallback):
            out.append((record, fallback))
    return out


def list_map_names(kind: str) -> list[str]:
    """Danh sách tên bản đồ của một nhóm (ưu tiên tên trong JSON, bỏ trùng)."""
    category = get_category(kind)
    if category is None or not category.folder:
        return []
    names: list[str] = []
    seen: set[str] = set()

    def _push(name: Any) -> None:
        text = str(name or "").strip()
        if not text:
            return
        norm = strip_vn_accents(text)
        if norm in seen:
            return
        seen.add(norm)
        names.append(text)

    for record, fallback in _load_map_records(category):
        _push(_record_map_name(record, fallback))
    names.sort(key=strip_vn_accents)
    return names


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "có" if value else "không"
    if isinstance(value, (int, float)):
        return f"{value:,}" if isinstance(value, int) else str(value)
    return str(value or "").strip()


def _render_entry(entry: dict[str, Any], *, depth: int = 0, max_lines: int = PAGE_MAX_LINES) -> list[str]:
    """Render một mục JSON thành các dòng gọn (đệ quy 1 cấp cho list/dict con)."""
    pad = "  " * depth
    lines: list[str] = []
    head_bits: list[str] = []
    for key in ("name", "title", "map", "area", "coords", "condition", "ending", "reward", "note"):
        val = entry.get(key)
        if isinstance(val, (str, int, float)) and str(val).strip():
            if key in ("name", "title") and depth == 0:
                head_bits.insert(0, f"**{_scalar(val)}**")
            else:
                head_bits.append(f"{key}: {_scalar(val)}")
    if head_bits:
        lines.append(f"{pad}• " + " | ".join(head_bits))
    for key, val in entry.items():
        if key in ("name", "title", "map", "area", "coords", "condition", "ending", "reward", "note"):
            continue
        if isinstance(val, list) and val:
            lines.append(f"{pad}  ‣ {key}:")
            for item in val[:6]:
                if isinstance(item, dict):
                    lines.extend(_render_entry(item, depth=depth + 2, max_lines=4))
                else:
                    lines.append(f"{pad}    · {_scalar(item)}")
        elif isinstance(val, dict) and val:
            lines.append(f"{pad}  ‣ {key}:")
            lines.extend(_render_entry(val, depth=depth + 2, max_lines=4))
        else:
            text = _scalar(val)
            if text:
                lines.append(f"{pad}  ‣ {key}: {text}")
        if len(lines) >= max_lines:
            lines.append(f"{pad}  …")
            break
    return lines


def _render_quest(quest: dict[str, Any]) -> list[str]:
    bits = [f"**{str(quest.get('name') or 'Nhiệm vụ')}**"]
    tier = str(quest.get("tier") or "").strip()
    if tier:
        bits.append(f"[{tier}]")
    area = str(quest.get("area") or "").strip()
    if area:
        bits.append(f"📍 {area}")
    coords = str(quest.get("coords") or quest.get("toa_do") or "").strip()
    if coords:
        bits.append(f"`{coords}`")
    lines = ["• " + " — ".join(bits)]
    for key in ("condition", "reward", "note", "requirement"):
        val = str(quest.get(key) or "").strip()
        if val:
            lines.append(f"   ↳ {val}")
    return lines


def _render_map_record(record: dict[str, Any], *, max_lines: int = 40) -> list[str]:
    """Render một bản đồ: bí danh + danh sách nhiệm vụ/kỳ ngộ kèm điều kiện."""
    lines: list[str] = []
    aliases = _record_aliases(record)
    if aliases:
        lines.append("• Bí danh: " + ", ".join(aliases[:8]))
    for key, val in record.items():
        if key in ("map", "aliases", "alias", "quests"):
            continue
        text = _scalar(val)
        if text:
            lines.append(f"• {key}: {text}")
    quests = [q for q in (record.get("quests") or []) if isinstance(q, dict)]
    if quests:
        lines.append(f"• Tổng **{len(quests)}** mục:")
    for quest in quests:
        if len(lines) >= max_lines:
            lines.append(f"   … còn {len(quests) - quests.index(quest)} mục nữa, dùng lệnh slash để xem đủ.")
            break
        lines.extend(_render_quest(quest))
    return lines[:max_lines]


def folder_map_lines(kind: str, map_name: str, *, max_lines: int = 40) -> list[str]:
    """Tìm bản đồ trong thư mục JSON của nhóm (khớp cả tên và bí danh)."""
    category = get_category(kind)
    name = str(map_name or "").strip()
    if category is None or not category.folder or not name:
        return []
    target = strip_vn_accents(name)
    for record, fallback in _load_map_records(category):
        candidates = [_record_map_name(record, fallback)] + _record_aliases(record)
        for cand in candidates:
            norm = strip_vn_accents(cand)
            if norm and (norm == target or target in norm or norm in target):
                lines = _render_map_record(record, max_lines=max_lines)
                if lines:
                    return lines
                break
    return []


# ==============================================================================
# 3. KẾT QUẢ TRA CỨU (TEXT/EMBED) — DÙNG CHUNG SLASH + BẢNG
# ==============================================================================
def format_hits_lines(hits: list[dict[str, Any]], *, limit: int = PAGE_MAX_LINES) -> list[str]:
    """Định dạng hit FTS cho người đọc; luôn cắt đuôi ``| Bí danh: ...``."""
    lines: list[str] = []
    for hit in hits or []:
        title = str(hit.get("title") or "").strip()
        content = strip_alias_tail(hit.get("content") or "")
        if not title and not content:
            continue
        lines.append(f"• **{title}** — {content}" if title else f"• {content}")
        if len(lines) >= limit:
            break
    return lines


def search_category_fts(kind: str, query: str, *, limit: int = 100) -> list[dict[str, Any]]:
    """Tìm FTS5 theo nguồn của nhóm; trả [] nếu FTS chưa sẵn sàng."""
    category = get_category(kind)
    if category is None or not (query or "").strip():
        return []
    sources = category.fts_source or ("knowledge",)
    try:
        return list(search_fts(query, source_types=sources, limit=limit) or [])
    except UI_ERRORS as err:  # FTS5 có thể không khả dụng trên một số bản SQLite
        _log.info("%s", f"[LOOKUP] FTS lỗi ({kind}, {query}): {err}")
        return []


def _context_fallback(kind: str, query: str) -> str:
    """Dự phòng khi FTS rỗng: dùng bộ trả lời ngữ cảnh Kỳ Ngộ/Nhân Gian sẵn có."""
    if kind == "ky_ngo":
        from community.game_search import search_ky_ngo_context

        text, _is_list = search_ky_ngo_context(query)
        return text
    if kind == "nhan_gian":
        from community.game_search import search_nhan_gian_context

        text, _is_list = search_nhan_gian_context(query)
        return text
    return ""


def build_map_detail_text(kind: str, map_name: str) -> str:
    """Soạn nội dung chi tiết một bản đồ: FTS → ngữ cảnh → tệp JSON → tri thức."""
    category = get_category(kind)
    name = str(map_name or "").strip()
    if category is None:
        return "⚠️ Nhóm tra cứu không hợp lệ."
    if not name:
        return "⚠️ Chưa chọn bản đồ."
    header = f"{category.emoji} **{category.label.upper()} — {name.upper()}**"

    if category.fts_source:
        hits = search_category_fts(kind, name, limit=100)
        if hits:
            body = "\n".join(format_hits_lines(hits, limit=PAGE_MAX_LINES))
            return f"{header}\n{body}"[:3900]

    lines = folder_map_lines(kind, name, max_lines=40)
    if lines:
        return f"{header}\n" + "\n".join(lines)[:3900]

    if category.fts_source:
        # Chỉ nhận ngữ cảnh dự phòng khi thật sự nhắc tới bản đồ đang tra (tránh
        # khớp mờ đưa ra dữ liệu của bản đồ khác).
        fallback = _context_fallback(kind, name)
        if fallback.strip() and strip_vn_accents(name) in strip_vn_accents(fallback):
            return f"{header}\n{fallback.strip()}"[:3900]

    if category.fts_source:
        # Nguồn khác (tri thức chung) có thể chứa thông tin liên quan.
        hits = search_category_fts("knowledge", name, limit=8)
        if hits:
            return f"{header}\n" + "\n".join(format_hits_lines(hits, limit=8))[:3900]

    return (
        f"{header}\n"
        f"Chưa có dữ liệu cho mục này trong `data/{category.folder}/`.\n"
        f"• Thử từ khóa khác (có dấu hoặc không dấu).\n"
        f"• Hoặc bấm **🔎 Tìm từ khóa** để tra toàn kho tri thức."
    )


# ==============================================================================
# 4. LỊCH SỰ KIỆN / TRỢ GIÚP / BẢNG XẾP HẠNG
# ==============================================================================
def build_events_embed() -> Any:
    """Embed lịch sự kiện bang (giống hệt ``/su_kien``)."""
    ev_data = get_events_data() or {}
    lines: list[str] = []
    bc = ev_data.get("bangchien") or {}
    if bc:
        lines.append(
            f"• **Bang Chiến**: Thứ 7 hằng tuần lúc "
            f"`{int(bc.get('start_hour', 19)):02d}:{int(bc.get('start_minute', 55)):02d}`"
        )
    for ev in ev_data.get("GUILD_REMINDER_EVENTS") or []:
        if not isinstance(ev, dict):
            continue
        eid = str(ev.get("id", "")).strip()
        at_s = str(ev.get("at", "")).strip()
        when_s = ", ".join(ev.get("dates") or ev.get("days") or ["Hằng ngày"])
        topic_s = str(ev.get("free_chat_topic") or eid).strip()
        lines.append(f"• **{topic_s}** (`{eid}`): `{at_s}` — {when_s}")
    body = "\n".join(lines) if lines else "Chưa có sự kiện nào được cấu hình."
    if discord is None:  # pragma: no cover
        return None
    return discord.Embed(title="📅 Lịch sự kiện Bang Linh Lung", description=body[:3900], color=0x57F287)


HELP_TEXT = (
    "**Tra cứu & AI**\n"
    "`/tim_thu` • `/bang_quynh` • `/su_kien` • `/hoi_ai` • `/cap` • `/bxh_chat`\n"
    "`/kyngo` • `/nhangian`\n\n"
    "**Kinh tế ảo & Cửa hàng** *(dùng được cả tiền tố `s`/`S` ở Giải trí đường)*\n"
    "`/diem_danh` (`sdiemdanh`) • `/vi` (`svi`) • `/an_xin` (`sanxin`) • `/tang_xu` (`stangxu`)\n"
    "`/cau_ca` (`scauca`) • `/dao_mo` (`sdaomo`) • `/cua_hang` (`scuahang`)\n"
    "`/mua` (`smua`) • `/ban` (`sban`) • `/tui` (`stui`) • `schatcay` • `sbosuutam` (`sbst`) • `/bxh_xu` (`sbxh`)\n"
    "`/chungkhoan` • `/vieclam` (bảng Giải Trí Đường)\n"
    "Ngân hàng: `/mo_tk` (`smotk`) • `/ngan_hang` (`snganhang`) • `/gui_tien` (`sgui`) • `/rut_tien` (`srut`) • `/vay_tien` (`svay`) • `/tra_no` (`strano`)\n"
    "Minigame chat nhanh: `stungxu <ngua|sap> <số>` • `staixiu <tai|xiu> <số>`\n\n"
    "**Quản trị (yêu cầu quyền)**\n"
    "`/setup_luu_phai` • `/channels` • `/sync_baodanh` • `sghim` • `sforget` • `ssynclog`"
)


def build_help_embed() -> Any:
    """Embed danh sách lệnh (giống hệt ``/tro_giup``)."""
    if discord is None:  # pragma: no cover
        return None
    return discord.Embed(title="📖 Danh sách lệnh Linh Lung AI Bot v4", description=HELP_TEXT, color=0x0F766E)


def build_activity_leaderboard_embed(*, limit: int = 10) -> Any:
    """Embed top thành viên sôi nổi (giống hệt ``/bxh_chat``)."""
    from community.community_features import _resolve_tier_for_level, get_activity_leaderboard

    rows = get_activity_leaderboard(int(limit or 10))
    if not rows or discord is None:
        return None
    lines = []
    for idx, r in enumerate(rows, 1):
        tier = _resolve_tier_for_level(int(r.get("level", 0)))
        lines.append(
            f"**{idx}.** {tier.get('emoji', '🌱')} **{r['display_name']}** — "
            f"**Lv.{int(r['level'])}** ({int(r['msg_count'])} tin)"
        )
    return discord.Embed(title="🏅 Bảng xếp hạng Đài Vinh Danh", description="\n".join(lines), color=0xD97706)


def build_economy_leaderboard_embed(*, limit: int = 10) -> Any:
    """Embed top phú hộ (giống hệt ``/bxh_xu``)."""
    from community.community_features import get_economy_leaderboard

    rows = get_economy_leaderboard(int(limit or 10))
    if not rows or discord is None:
        return None
    lines = [f"**{idx}.** **{r['display_name']}** — **{int(r['balance']):,} Ngân phiếu**" for idx, r in enumerate(rows, 1)]
    return discord.Embed(title="🏆 Phú Hộ Giải Trí Đường", description="\n".join(lines), color=0xF59E0B)


# ==============================================================================
# 5. HỎI AI / CỔ PHIẾU / VIỆC LÀM
# ==============================================================================
def answer_ai_question(question: str, character_key: str, sender_name: str) -> tuple[str, str]:
    """Trả ``(tên_nhân_vật, câu_trả_lời)`` — chạy qua ``asyncio.to_thread`` ở tầng UI."""
    chars = (get_characters_config() or {}).get("characters") or {}
    ck = character_key if character_key in chars else random.choice(["char_1", "char_2"])
    _raw_stopwords = (get_characters_config() or {}).get("VN_STOPWORDS") or []
    stopwords: set[str] | None = {str(w) for w in _raw_stopwords} if _raw_stopwords else None
    k_ctx = format_relevant_knowledge(question, stopwords, 5)
    arch_ctx = search_historical_context(question, stopwords)
    inst = (
        f"Thành viên '{sender_name}' hỏi qua bảng Tra Cứu: \"{question}\". "
        "Hãy trả lời tự nhiên, đúng trọng tâm và đúng tính cách nhân vật."
    )
    try:
        reply_txt = generate_reply_sync(str(ck), inst, True, arch_ctx, k_ctx, "", None)
    except UI_ERRORS as err:  # AI là dịch vụ ngoài: lỗi mạng/khoá vẫn phải trả lời lịch sự
        _log.info("%s", f"[LOOKUP] Hỏi AI lỗi: {err}")
        reply_txt = f"⚠️ Hiện chưa thể phản hồi ngay: {err}"
    final_reply = (reply_txt or "").strip() or "Hiện mình chưa nghĩ ra câu trả lời phù hợp, bạn hỏi rõ hơn giúp mình nhé!"
    cname = str((chars.get(ck) or {}).get("name") or ("Jessica" if str(ck) == "char_1" else "Mị Tỷ"))
    return cname, final_reply[:1900]


def build_stock_payload(symbol: str, *, days: int = 7) -> tuple[str, str, bytes]:
    """Trả ``(text, filename, png_bytes)`` cho một mã cổ phiếu."""
    from services.weekly_stock_chart import fetch_weekly_stock_series, render_weekly_stock_chart_png

    series = fetch_weekly_stock_series(symbol, days=int(days))
    png = render_weekly_stock_chart_png(symbol, days=int(days))
    text = (
        f"📈 **{series['symbol']}** ({series['name']}) — "
        f"Giá hiện tại: **{series['current_price']:,.0f} Ngân phiếu**"
    )
    return text, f"{series['symbol']}_weekly.png", png


def build_company_text(code: str) -> tuple[str, bool]:
    """Trả ``(text, tìm_thấy)`` cho tra cứu công ty việc làm."""
    from economy.job_ui import CORPORATIONS

    key = str(code or "").strip().upper()
    info = CORPORATIONS.get(key)
    if info:
        cname = info.get("name", key)
        cmd_hint = info.get("job_cmd", "swork")
        return (f"🏢 **{cname}** (`{key}`) — Lệnh tiền tố nhanh: `{cmd_hint}` / `swork`"), True
    listing = ", ".join(f"`{k}`" for k in sorted(CORPORATIONS.keys())[:10])
    return (
        f"🏢 Các công ty hiện có: {listing}\n"
        "Lệnh tiền tố song song: `swork`, `scauca`, `sdaomo`, `ssanthu`, `schatcay`, `scd`."
    ), False


def build_job_listing_embed() -> Any:
    """Embed 7 tập đoàn (dùng cho nút ``Việc làm`` của bảng Giải trí)."""
    from economy.job_ui import CORPORATIONS, build_job_hub_embed

    try:
        return build_job_hub_embed()
    except UI_ERRORS as err:  # pragma: no cover - hàm thuần UI, phòng khi đổi chữ ký
        _log.info("%s", f"[LOOKUP] Không dựng được job hub embed: {err}")
        if discord is None:
            return None
        lines = [
            f"• **{info.get('name', code)}** (`{code}`) — `{info.get('job_cmd', 'swork')}`"
            for code, info in sorted(CORPORATIONS.items())
        ]
        return discord.Embed(title="🏢 Tập đoàn & việc làm", description="\n".join(lines)[:4000], color=0x0F766E)


def knowledge_lines(keyword: str, *, limit: int = MAX_KNOWLEDGE_ITEMS) -> list[str]:
    """Tra kho tri thức đơn giản (dùng cho tìm từ khóa không qua FTS)."""
    q = (keyword or "").strip().lower()
    if not q:
        return []
    tokens = [t for t in re.split(r"\s+", q) if t]
    lines: list[str] = []
    for item in list_knowledge(int(limit)) or []:
        subj = str(item.get("subject", "")).strip()
        fact = str(item.get("fact", "")).strip()
        blob = f"{subj} {fact}".lower()
        if all(t in blob for t in tokens):
            lines.append(f"• `#{item.get('id')}` **{subj}**: {fact}" if subj else f"• `#{item.get('id')}` {fact}")
    return lines


def build_lines_embed(
    lines: list[str],
    title: str,
    *,
    owner_id: int = 0,
    color: int = 0x5865F2,
    empty_text: str = "Không tìm thấy mục nào khớp. Thử từ khóa ngắn hơn hoặc không dấu.",
    view_timeout: float = 900.0,
) -> tuple[Any, Any]:
    """Dựng ``(embed, view|None)`` từ danh sách dòng — **phải gọi trên event loop chính**.

    Hàm này tạo :class:`core.commands.KnowledgePaginationView`; nơi gọi chỉ được
    lấy dữ liệu trong ``asyncio.to_thread`` rồi mới gọi hàm này ở main loop.
    """
    if discord is None:  # pragma: no cover - môi trường tối giản
        return (None, None)
    clean = [str(line).strip() for line in (lines or []) if str(line).strip()]
    full_title = f"{title} ({len(clean)} mục)"
    if not clean:
        return (discord.Embed(title=full_title, description=empty_text, color=color), None)
    from core.commands import KnowledgePaginationView, _paginate_lines

    pages = _paginate_lines(clean)
    if len(pages) == 1:
        return (discord.Embed(title=full_title, description=pages[0], color=color), None)
    view = KnowledgePaginationView(pages, full_title, int(owner_id or 0), timeout=float(view_timeout))
    return (view.build_embed(), view)


def collect_keyword_lines(keyword: str, *, limit: int = 200) -> list[str]:
    """Lấy dữ liệu cho tìm từ khóa (chạy trong thread được).

    Khi tra theo chủ đề/cụm từ, chỉ giữ hit chứa **nguyên cụm** (bỏ dấu/hoa thường)
    để không lẫn kết quả nhiễu do FTS5 tách từ.
    """
    q = str(keyword or "").strip()
    if not q:
        return []
    hits = search_category_fts("knowledge", q, limit=100)
    if hits:
        filtered = [
            h
            for h in hits
            if contains_phrase(f"{h.get('title') or ''} {h.get('content') or ''}", q)
        ]
        if filtered:
            return format_hits_lines(filtered, limit=limit)
    fallback = knowledge_lines(q, limit=max(int(limit), 100))
    return [line for line in fallback if contains_phrase(line, q)][:limit]


def build_keyword_result_embed(
    keyword: str,
    *,
    owner_id: int = 0,
    lines: list[str] | None = None,
) -> tuple[Any, Any]:
    """Tìm từ khóa toàn kho tri thức, trả ``(embed, view|None)``.

    ``lines`` cho phép nơi gọi lấy dữ liệu trước (trong ``to_thread``) rồi mới
    dựng Embed/View trên event loop chính.
    """
    q = str(keyword or "").strip()
    if not q or discord is None:
        return (None, None)
    data = list(lines) if lines is not None else collect_keyword_lines(q)
    return build_lines_embed(
        data,
        f"🔍 Từ khóa `{q}`",
        owner_id=owner_id,
        color=0x5865F2,
        empty_text="Không tìm thấy mục nào khớp. Thử từ khóa ngắn hơn hoặc không dấu.",
    )


def build_bang_quynh_embed(
    *,
    owner_id: int = 0,
    lines: list[str] | None = None,
) -> tuple[Any, Any]:
    """Tra cứu Băng Quỳnh (dùng chung cho hub; dữ liệu lấy trong ``to_thread``)."""
    data = list(lines) if lines is not None else collect_bang_quynh_lines()
    return build_lines_embed(
        data,
        "❄️ Bảng Quỳnh — kho tri thức",
        owner_id=owner_id,
        color=0x38BDF8,
        empty_text="Chưa có mục Băng Quỳnh nào trong kho tri thức.",
    )


def collect_bang_quynh_lines(*, limit: int = MAX_KNOWLEDGE_ITEMS) -> list[str]:
    """Thu thập các mục kho tri thức nhắc tới ``băng quỳnh`` (chạy trong thread được)."""
    lines: list[str] = []
    for item in list_knowledge(int(limit)) or []:
        subj = str(item.get("subject", "")).strip()
        fact = str(item.get("fact", "")).strip()
        blob = f"{subj} {fact}"
        if not contains_phrase(blob, "băng quỳnh"):
            continue
        lines.append(f"• `#{item.get('id')}` **{subj}**: {fact}" if subj else f"• `#{item.get('id')}` {fact}")
    return lines


def build_fts_embed(
    kind: str,
    query: str,
    *,
    owner_id: int = 0,
    hits: list[dict[str, Any]] | None = None,
) -> tuple[Any, Any]:
    """Trả ``(embed, view|None)`` cho kết quả FTS của một nhóm (có phân trang).

    ``hits`` cho phép lấy dữ liệu trong ``to_thread`` trước; View phân trang phải
    được tạo ở đây, tức trên event loop chính.
    """
    category = get_category(kind)
    heading = f"{category.emoji} {category.label} — {query}" if category else f"🔎 {query}"
    data = list(hits) if hits is not None else search_category_fts(kind, query, limit=100)
    color = category.color if category else 0x5865F2
    if not data:
        if discord is None:
            return (None, None)
        return (
            discord.Embed(
                title=f"{heading} (0 mục)",
                description="Không tìm thấy kết quả phù hợp.",
                color=color,
            ),
            None,
        )
    lines = format_hits_lines(data, limit=200)
    return build_lines_embed(
        lines,
        heading,
        owner_id=owner_id,
        color=color,
        empty_text="Không tìm thấy kết quả phù hợp.",
    )


def fts_ready() -> bool:
    """Cho biết FTS5 có sẵn sàng không (dùng cho gợi ý UI)."""
    try:
        from services.fts_search import is_fts5_available

        return bool(is_fts5_available())
    except UI_ERRORS:  # pragma: no cover - phòng khi module đổi API
        return False


__all__ = [
    "DETAIL_MAX_CHARS",
    "HELP_TEXT",
    "LOOKUP_CATEGORIES",
    "LOOKUP_CATEGORY_MAP",
    "LookupCategory",
    "PAGE_MAX_LINES",
    "answer_ai_question",
    "build_activity_leaderboard_embed",
    "build_bang_quynh_embed",
    "build_company_text",
    "build_economy_leaderboard_embed",
    "build_events_embed",
    "build_fts_embed",
    "build_help_embed",
    "build_job_listing_embed",
    "build_keyword_result_embed",
    "build_lines_embed",
    "build_map_detail_text",
    "build_stock_payload",
    "category_dir",
    "collect_bang_quynh_lines",
    "collect_keyword_lines",
    "contains_phrase",
    "folder_map_lines",
    "format_hits_lines",
    "fts_ready",
    "get_category",
    "knowledge_lines",
    "list_map_names",
    "map_categories",
    "normalize_phrase",
    "search_category_fts",
    "strip_alias_tail",
    "strip_vn_accents",
    "topic_categories",
]
