import re
import unicodedata

from shared.config import get_ky_ngo_data, get_nhan_gian_data

_UNINDEXED_MAPS = ("dong cuc hai",)
_GENERIC_OTHER_CATS = ("hong tran", "noi cong", "tuyet ky", "thanh tuu", "cam nang")
_EXPLICIT_LIST_WORDS = (
    "tổng hợp",
    "tong hop",
    "danh sách",
    "danh sach",
    "toàn bộ",
    "toan bo",
    "tất cả",
    "tat ca",
    "những gì",
    "nhung gi",
    "có mấy",
    "co may",
)
_OVERVIEW_WORDS = (
    "tong hop",
    "map nao",
    "khu vuc nao",
    "bao nhieu",
    "duoc khong",
    "co nhung",
    "co may",
    "danh sach",
    "toan bo",
    "tat ca",
)
_FUZZY_STOPWORDS = {
    "o", "tai", "la", "va", "co", "gi", "dau", "nao", "cho", "cua",
    "tu", "den", "len", "xuong", "voi", "khi", "ma", "nhu", "bi", "duoc",
    "khong", "ai", "sao", "cach", "lam", "xem", "hoi", "xin", "map", "ban", "do",
    "ky", "ngo", "nhan", "gian", "dai", "trung", "tieu", "cat", "hung",
}


def _strip_vn_accents(s: str) -> str:
    txt = unicodedata.normalize("NFD", (s or "").replace("đ", "d").replace("Đ", "D"))
    return "".join(ch for ch in txt if unicodedata.category(ch) != "Mn").lower().strip()


def _has_phrase(text: str, phrase: str) -> bool:
    if not text or not phrase:
        return False
    return re.search(rf"\b{re.escape(phrase)}\b", text) is not None


def _has_ky_ngo_explicit(q_low: str, q_norm: str) -> bool:
    if any(_has_phrase(q_norm, w) for w in ("ky ngo", "dai cat", "trung cat", "tieu cat")):
        return True
    return _has_phrase(q_low, "hung")


def _quest_name_variants(name: str) -> list[str]:
    raw = str(name or "").strip()
    if not raw:
        return []
    parts = [p.strip() for p in raw.split("/") if p.strip()]
    variants: list[str] = []
    for p in [raw] + parts:
        p_clean = re.sub(r"\([^)]*\)", " ", p).strip()
        p_clean = re.sub(r"(?:\s+\d+(?:/\d+)*)+$", "", p_clean).strip()
        for cand in (p, p_clean):
            cn = _strip_vn_accents(cand)
            if cn and cn not in variants:
                variants.append(cn)
    return variants


def search_ky_ngo_context(query_text: str) -> tuple[str, bool]:
    maps = get_ky_ngo_data()
    if not maps or not (query_text or "").strip():
        return ("", False)
    q_low = query_text.lower()
    q_norm = _strip_vn_accents(query_text)
    asking_other_category = any(_has_phrase(q_norm, w) for w in ("nhan gian",) + _GENERIC_OTHER_CATS)
    asking_ky_ngo_explicit = _has_ky_ngo_explicit(q_low, q_norm)
    if asking_other_category and not asking_ky_ngo_explicit:
        return ("", False)

    tier_defs = [
        ("Đại Cát", ("đại cát", "dai cat"), True),
        ("Trung Cát", ("trung cát", "trung cat"), True),
        ("Tiểu Cát", ("tiểu cát", "tieu cat"), True),
        ("Hung", ("hung",), False),
    ]
    target_tier = ""
    for t_label, t_aliases, allow_norm in tier_defs:
        matched = False
        for al in t_aliases:
            if _has_phrase(q_low, al) or (allow_norm and _has_phrase(q_norm, al)):
                matched = True
                break
        if matched:
            target_tier = t_label
            break

    matched_map = None
    best_alias_len = 0
    for m_obj in maps:
        m_name = str(m_obj.get("map") or "").strip()
        aliases = [m_name] + [str(a).strip() for a in (m_obj.get("aliases") or []) if str(a).strip()]
        for al in aliases:
            al_norm = _strip_vn_accents(al)
            if not al_norm:
                continue
            if _has_phrase(q_norm, al_norm) and len(al_norm) > best_alias_len:
                matched_map = m_obj
                best_alias_len = len(al_norm)

    is_list_intent = bool(target_tier) or any(w in q_low for w in _EXPLICIT_LIST_WORDS)

    def _fmt_q(map_name: str, q: dict) -> str:
        tier = str(q.get("tier") or "").strip()
        name = str(q.get("name") or "").strip()
        area = str(q.get("area") or "").strip()
        coords = str(q.get("coords") or "").strip()
        cond = str(q.get("condition") or "").strip()
        kind = f"Kỳ Ngộ ({tier})" if tier else "Kỳ Ngộ"
        head = f"• Bản đồ: {map_name} | Loại: {kind} | **{name}**"
        loc = " — ".join(p for p in (area, coords) if p)
        if loc:
            head += f" ({loc})"
        if cond:
            head += f": {cond}"
        return head

    if matched_map is not None:
        m_name = str(matched_map.get("map") or "").strip()
        quests = [q for q in (matched_map.get("quests") or []) if isinstance(q, dict)]
        if target_tier:
            filtered = [q for q in quests if _strip_vn_accents(str(q.get("tier") or "")) == _strip_vn_accents(target_tier)]
            if filtered:
                lines = [_fmt_q(m_name, q) for q in filtered]
                return (f"[DỮ LIỆU KỲ NGỘ {m_name.upper()} — {target_tier.upper()} ({len(lines)} mục)]:\n" + "\n".join(lines), True)
            return ("", False)

        # Kiểm tra xem người dùng có hỏi đích danh tên 1 kỳ ngộ cụ thể trong map không
        exact_matched = []
        for q in quests:
            q_name_n = _strip_vn_accents(str(q.get("name") or ""))
            variants = [re.sub(r"\([^)]*\)", "", v).strip() for v in q_name_n.split("/") if v.strip()]
            if any(len(v) >= 4 and _has_phrase(q_norm, v) for v in variants):
                exact_matched.append(q)
        if exact_matched and not is_list_intent:
            lines = [_fmt_q(m_name, q) for q in exact_matched[:6]]
            return (f"[DỮ LIỆU KỲ NGỘ {m_name.upper()}]:\n" + "\n".join(lines), False)

        if is_list_intent or (any(w in q_low for w in ("kỳ ngộ", "ky ngo")) and not exact_matched):
            stop_map = set(re.split(r"[^a-z0-9]+", _strip_vn_accents(m_name))) | {
                "ky", "ngo", "o", "tai", "map", "ban", "do", "lam", "sao", "cach",
                "kich", "hoat", "hoi", "ve", "cho", "xin", "co", "gi", "nhung", "nao",
                "duoc", "khong", "cac", "nhieu", "danh", "sach", "toan", "bo", "tat",
                "ca", "tong", "hop", "may", "gom",
            }
            rem_tokens = [t for t in re.split(r"[^a-z0-9]+", q_norm) if len(t) >= 2 and t not in stop_map]
            if is_list_intent or not rem_tokens:
                lines = [_fmt_q(m_name, q) for q in quests]
                if lines:
                    return (f"[DỮ LIỆU KỲ NGỘ {m_name.upper()} ({len(lines)} mục)]:\n" + "\n".join(lines), True)
                return ("", False)

        q_tokens = [t for t in re.split(r"[^a-z0-9]+", q_norm) if len(t) >= 2]
        scored = []
        for q in quests:
            name_n = _strip_vn_accents(str(q.get("name") or ""))
            hay = _strip_vn_accents(f"{q.get('name', '')} {q.get('area', '')} {q.get('condition', '')}")
            sc = sum(2 if _has_phrase(name_n, t) else (1 if _has_phrase(hay, t) else 0) for t in q_tokens)
            if sc > 0:
                scored.append((sc, q))
        scored.sort(key=lambda x: x[0], reverse=True)
        picked = [q for _, q in scored[:8]] if scored else quests[:8]
        if picked:
            lines = [_fmt_q(m_name, q) for q in picked]
            return (f"[DỮ LIỆU KỲ NGỘ {m_name.upper()}]:\n" + "\n".join(lines), False)
        return ("", False)

    # Nếu người dùng hỏi map chưa nạp JSON (vd: Đông Cực Hải) -> nhường cho web search
    if any(_has_phrase(q_norm, um) for um in _UNINDEXED_MAPS):
        return ("", False)

    # Search across all maps by quest name / area / condition
    if _has_phrase(q_norm, "ky ngo") and any(_has_phrase(q_norm, w) for w in _OVERVIEW_WORDS):
        summary = ", ".join(f"{m.get('map')} ({len(m.get('quests') or [])})" for m in maps)
        tot = sum(len(m.get("quests") or []) for m in maps)
        return (f"[TỔNG QUAN KHO KỲ NGỘ ({len(maps)} khu vực — {tot} nhiệm vụ)]: {summary}. Hãy hỏi kèm tên khu vực hoặc tên kỳ ngộ cụ thể để xem chi tiết.", False)

    exact_all = []
    for m_obj in maps:
        m_name = str(m_obj.get("map") or "").strip()
        for q in (m_obj.get("quests") or []):
            if not isinstance(q, dict):
                continue
            if any(len(vn.split()) >= 2 and _has_phrase(q_norm, vn) for vn in _quest_name_variants(q.get("name") or "")):
                exact_all.append((m_name, q))
    if exact_all:
        lines = [_fmt_q(mn, q) for mn, q in exact_all[:6]]
        return ("[DỮ LIỆU KỲ NGỘ KHỚP CHÍNH XÁC TÊN NHIỆM VỤ — TRẢ LỜI ĐẦY ĐỦ KHU VỰC, PHẨM CẤP, VỊ TRÍ/TỌA ĐỘ VÀ ĐIỀU KIỆN KÍCH HOẠT/CÁCH LÀM]:\n" + "\n".join(lines), False)

    stop_norm = {"ky", "ngo", "o", "tai", "map", "ban", "do", "huong", "dan", "cach", "lam", "toa", "cho", "toi", "voi", "la", "gi"}
    q_tokens = [t for t in re.split(r"[^a-z0-9]+", q_norm) if len(t) >= 2 and t not in stop_norm]
    if not q_tokens:
        return ("", False)
    scored_all = []
    for m_obj in maps:
        m_name = str(m_obj.get("map") or "").strip()
        for q in (m_obj.get("quests") or []):
            if not isinstance(q, dict):
                continue
            name_n = _strip_vn_accents(str(q.get("name") or ""))
            hay = _strip_vn_accents(f"{q.get('name', '')} {q.get('area', '')} {q.get('condition', '')}")
            sc = sum(2 if _has_phrase(name_n, t) else (1 if _has_phrase(hay, t) else 0) for t in q_tokens)
            if sc >= max(2, len(q_tokens)):
                scored_all.append((sc, m_name, q))
    scored_all.sort(key=lambda x: x[0], reverse=True)
    if scored_all:
        lines = [_fmt_q(mn, q) for _, mn, q in scored_all[:6]]
        return ("[DỮ LIỆU KỲ NGỘ KHỚP TỪ KHO MAP]:\n" + "\n".join(lines), False)
    return ("", False)


def search_nhan_gian_context(query_text: str) -> tuple[str, bool]:
    maps = get_nhan_gian_data()
    if not maps or not (query_text or "").strip():
        return ("", False)
    q_low = query_text.lower()
    q_norm = _strip_vn_accents(query_text)
    asking_ng_explicit = _has_phrase(q_norm, "nhan gian")
    asking_ky_ngo = _has_ky_ngo_explicit(q_low, q_norm)
    asking_other_category = any(_has_phrase(q_norm, w) for w in _GENERIC_OTHER_CATS)
    if (asking_ky_ngo or asking_other_category) and not asking_ng_explicit:
        return ("", False)

    matched_map = None
    best_alias_len = 0
    for m_obj in maps:
        m_name = str(m_obj.get("map") or "").strip()
        aliases = [m_name] + [str(a).strip() for a in (m_obj.get("aliases") or []) if str(a).strip()]
        for al in aliases:
            al_norm = _strip_vn_accents(al)
            if al_norm and _has_phrase(q_norm, al_norm) and len(al_norm) > best_alias_len:
                matched_map = m_obj
                best_alias_len = len(al_norm)

    is_list_intent = any(w in q_low for w in _EXPLICIT_LIST_WORDS)

    def _fmt_ng(map_name: str, q: dict) -> str:
        name = str(q.get("name") or "").strip()
        area = str(q.get("area") or "").strip()
        coords = str(q.get("coords") or "").strip()
        cond = str(q.get("condition") or "").strip()
        ending = str(q.get("ending") or "").strip()
        head = f"• Bản đồ: {map_name} | Loại: Nhân Gian | **{name}**"
        loc = " — ".join(p for p in (area, coords) if p)
        if loc:
            head += f" ({loc})"
        if cond:
            head += f": {cond}"
        if ending:
            head += f" | Kết cục: {ending}"
        return head

    if matched_map is not None:
        m_name = str(matched_map.get("map") or "").strip()
        quests = [q for q in (matched_map.get("quests") or []) if isinstance(q, dict)]
        exact_matched = []
        for q in quests:
            q_name_n = _strip_vn_accents(str(q.get("name") or ""))
            variants = [re.sub(r"\([^)]*\)", "", v).strip() for v in q_name_n.split("/") if v.strip()]
            if any(len(v) >= 4 and _has_phrase(q_norm, v) for v in variants):
                exact_matched.append(q)
        if exact_matched and not is_list_intent:
            lines = [_fmt_ng(m_name, q) for q in exact_matched[:6]]
            return (f"[DỮ LIỆU NHÂN GIAN {m_name.upper()}]:\n" + "\n".join(lines), False)

        stop_map = set(re.split(r"[^a-z0-9]+", _strip_vn_accents(m_name))) | {
            "nhan", "gian", "o", "tai", "map", "ban", "do", "lam", "sao", "cach",
            "kich", "hoat", "hoi", "ve", "cho", "xin", "co", "gi", "nhung", "nao",
            "duoc", "khong", "cac", "nhieu", "danh", "sach", "toan", "bo", "tat",
            "ca", "tong", "hop", "may", "gom",
        }
        rem_tokens = [t for t in re.split(r"[^a-z0-9]+", q_norm) if len(t) >= 2 and t not in stop_map]
        if is_list_intent or (not rem_tokens and asking_ng_explicit):
            lines = [_fmt_ng(m_name, q) for q in quests]
            if lines:
                return (f"[DỮ LIỆU NHÂN GIAN {m_name.upper()} ({len(lines)} mục)]:\n" + "\n".join(lines), True)
            return ("", False)

        q_tokens = [t for t in re.split(r"[^a-z0-9]+", q_norm) if len(t) >= 2]
        scored = []
        for q in quests:
            name_n = _strip_vn_accents(str(q.get("name") or ""))
            hay = _strip_vn_accents(f"{q.get('name', '')} {q.get('area', '')} {q.get('condition', '')} {q.get('ending', '')}")
            sc = sum(2 if _has_phrase(name_n, t) else (1 if _has_phrase(hay, t) else 0) for t in q_tokens)
            if sc > 0:
                scored.append((sc, q))
        scored.sort(key=lambda x: x[0], reverse=True)
        picked = [q for _, q in scored[:8]] if scored else quests[:8]
        if picked:
            lines = [_fmt_ng(m_name, q) for q in picked]
            return (f"[DỮ LIỆU NHÂN GIAN {m_name.upper()}]:\n" + "\n".join(lines), False)
        return ("", False)

    # Nếu người dùng hỏi map chưa nạp JSON (vd: Đông Cực Hải) -> nhường cho web search
    if any(_has_phrase(q_norm, um) for um in _UNINDEXED_MAPS):
        return ("", False)

    if asking_ng_explicit and any(_has_phrase(q_norm, w) for w in _OVERVIEW_WORDS):
        summary = ", ".join(f"{m.get('map')} ({len(m.get('quests') or [])})" for m in maps)
        tot = sum(len(m.get("quests") or []) for m in maps)
        return (f"[TỔNG QUAN KHO NHÂN GIAN ({len(maps)} khu vực — {tot} nhiệm vụ)]: {summary}. Hãy hỏi kèm tên khu vực hoặc tên nhiệm vụ Nhân Gian cụ thể để xem chi tiết.", False)

    exact_all = []
    for m_obj in maps:
        m_name = str(m_obj.get("map") or "").strip()
        for q in (m_obj.get("quests") or []):
            if not isinstance(q, dict):
                continue
            if any(len(vn.split()) >= 2 and _has_phrase(q_norm, vn) for vn in _quest_name_variants(q.get("name") or "")):
                exact_all.append((m_name, q))
    if exact_all:
        lines = [_fmt_ng(mn, q) for mn, q in exact_all[:6]]
        return ("[DỮ LIỆU NHÂN GIAN KHỚP CHÍNH XÁC TÊN NHIỆM VỤ — TRẢ LỜI ĐẦY ĐỦ KHU VỰC, VỊ TRÍ/TỌA ĐỘ, ĐIỀU KIỆN KÍCH HOẠT/CÁCH LÀM VÀ KẾT CỤC]:\n" + "\n".join(lines), False)

    stop_norm = {"nhan", "gian", "o", "tai", "map", "ban", "do", "huong", "dan", "cach", "lam", "toa", "cho", "toi", "voi", "la", "gi"}
    q_tokens = [t for t in re.split(r"[^a-z0-9]+", q_norm) if len(t) >= 2 and t not in stop_norm]
    if not q_tokens:
        return ("", False)
    scored_all = []
    for m_obj in maps:
        m_name = str(m_obj.get("map") or "").strip()
        for q in (m_obj.get("quests") or []):
            if not isinstance(q, dict):
                continue
            name_n = _strip_vn_accents(str(q.get("name") or ""))
            hay = _strip_vn_accents(f"{q.get('name', '')} {q.get('area', '')} {q.get('condition', '')} {q.get('ending', '')}")
            sc = sum(2 if _has_phrase(name_n, t) else (1 if _has_phrase(hay, t) else 0) for t in q_tokens)
            if sc >= max(2, len(q_tokens)):
                scored_all.append((sc, m_name, q))
    scored_all.sort(key=lambda x: x[0], reverse=True)
    if scored_all:
        lines = [_fmt_ng(mn, q) for _, mn, q in scored_all[:6]]
        return ("[DỮ LIỆU NHÂN GIAN KHỚP TỪ KHO MAP]:\n" + "\n".join(lines), False)
    return ("", False)


def has_exact_quest_match(query_text: str) -> bool:
    q_norm = _strip_vn_accents(query_text or "")
    if not q_norm:
        return False
    q_words = [t for t in re.split(r"[^a-z0-9]+", q_norm) if t]
    for m_obj in (get_ky_ngo_data() or []) + (get_nhan_gian_data() or []):
        for q in (m_obj.get("quests") or []):
            if not isinstance(q, dict):
                continue
            for vn in _quest_name_variants(q.get("name") or ""):
                name_words = [t for t in re.split(r"[^a-z0-9]+", vn) if t]
                if len(name_words) >= 2 and _has_phrase(q_norm, vn):
                    return True
                sig_words = [w for w in name_words if w not in _FUZZY_STOPWORDS and len(w) >= 2]
                if len(sig_words) >= 3 and len(q_words) <= 12:
                    matched_cnt = sum(1 for w in sig_words if _has_phrase(q_norm, w))
                    if matched_cnt >= len(sig_words) - 1:
                        return True
    return False
