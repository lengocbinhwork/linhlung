from shared.logger_setup import get_logger
_log = get_logger("web_research")

import asyncio
import html as _html
import json
import re
from urllib.parse import quote_plus

try:
    import aiohttp
except ImportError:
    aiohttp = None  # type: ignore[assignment]

try:
    from google.genai import types
except ImportError:
    types = None  # type: ignore[assignment]

from shared.errors import NET_ERRORS
from shared.config import (
    FALLBACK_MODELS,
    get_cached_gemini_clients,
    get_characters_config,
)
from services.gdrive_sync import sync_knowledge_to_drive_sync
from shared.runtime_hooks import (
    format_relevant_knowledge,
    upsert_knowledge_item,
)
from services.utils import (
    expand_search_query,
    is_clean_knowledge_fact,
    is_web_search_allowed,
    write_daily_log,
)

_discover_locks: dict[str, asyncio.Lock] = {}
class _LoopSafeLock:
    """Async lock bound lazily per running event loop to avoid cross-loop errors."""

    def __init__(self):
        self._locks: dict[int, asyncio.Lock] = {}

    def _get(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        lid = id(loop)
        lk = self._locks.get(lid)
        if lk is None:
            lk = asyncio.Lock()
            self._locks[lid] = lk
        return lk

    async def __aenter__(self):
        await self._get().acquire()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self._get().release()
        return False


state_lock = _LoopSafeLock()

#: Trần byte đọc từ mỗi phản hồi web công khai (SEC-03 — V6.1).
_WEB_FETCH_MAX_BYTES = 512 * 1024


def extract_facts_with_gemini_sync(speaker: str, text: str, roles_str: str = "") -> list[dict]:
    clients = get_cached_gemini_clients()
    if not clients or types is None:
        return []
    role_line = f"Chức vụ/Môn phái hiện tại trên Discord của '{speaker}': {roles_str}\n" if roles_str else ""
    prompt = (
        "Bạn là bộ lọc trích xuất tri thức dài hạn cho bang hội Linh Lung (game Nghịch Thủy Hàn).\n"
        f"{role_line}Nội dung từ '{speaker}': \"{text[:2500]}\"\n\n"
        "Trích xuất thông tin đáng nhớ lâu dài (thành viên/môn phái/chức vụ/sở thích, mẹo/tọa độ game, lịch/quy ước bang, tài liệu hướng dẫn, yêu cầu ghi nhớ).\n"
        "Không có thì trả về đúng: NONE\n"
        "Có thì trả về JSON array tối đa 2 phần tử: "
        '[{"category": "thanh_vien|meo_game|quy_uoc_bang", "subject": "tên/chủ đề", "fact": "tóm tắt <180 ký tự"}]'
    )
    for _k_idx, _k_tot, extractor_client in clients[:min(4, len(clients))]:
        for model_name in FALLBACK_MODELS:
            try:
                resp = extractor_client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(temperature=0.1, max_output_tokens=220),
                )
                raw = (getattr(resp, "text", None) or "").strip()
                if not raw or raw.upper() == "NONE":
                    return []
                m = re.search(r"\[.*\]", raw, flags=re.DOTALL)
                if m:
                    parsed = json.loads(m.group(0))
                    if isinstance(parsed, list):
                        return [x for x in parsed if isinstance(x, dict)]
            except Exception as exc:
                if "429" in repr(exc) or "RESOURCE_EXHAUSTED" in repr(exc):
                    break
                _log.info("%s", f'[LEARN-EXTRACT] Lỗi model {model_name}: {type(exc).__name__}')
                continue
    return []


def should_attempt_learning(text: str) -> bool:
    clean = (text or "").strip()
    if len(clean) < 14 or clean.startswith(("+", "/", "!", ".")):
        return False
    cfg = get_characters_config()
    explicit_keywords = cfg["EXPLICIT_LEARN_KEYWORDS"]
    extra_hints = cfg["LEARNING_HINT_KEYWORDS"]
    low = clean.lower()
    if any(k in low for k in explicit_keywords):
        return True
    if extra_hints and any(k in low for k in extra_hints):
        return True
    if len(clean) >= 40 and not clean.endswith("?") and any(
        w in low for w in (" là ", " nằm ở", " ở khu ", " mở lúc", " vào lúc", " cần ")
    ):
        return True
    return False


async def learn_from_message_bg(speaker: str, text: str, roles_str: str = ""):
    try:
        facts = await asyncio.to_thread(extract_facts_with_gemini_sync, speaker, text, roles_str)
        if not facts:
            return
        changed = False
        async with state_lock:
            for item in facts[:2]:
                fact_text = str(item.get("fact", "")).strip()
                if (
                    roles_str
                    and roles_str != "Thành viên"
                    and str(item.get("category", "")) == "thanh_vien"
                    and roles_str.lower() not in fact_text.lower()
                ):
                    fact_text = f"{fact_text} [Role: {roles_str}]"
                ok = await asyncio.to_thread(
                    upsert_knowledge_item,
                    str(item.get("category", "chung")),
                    str(item.get("subject", speaker)),
                    fact_text,
                    speaker,
                )
                if ok:
                    changed = True
                    await asyncio.to_thread(
                        write_daily_log,
                        "SYSTEM",
                        f"[TỰ HỌC] ({item.get('category', 'chung')}) {fact_text}",
                        "LEARN",
                    )
        if changed:
            await asyncio.to_thread(sync_knowledge_to_drive_sync)
    except Exception as e:
        _log.info("%s", f'[LEARN] Lỗi tự học nền: {e}')


async def _public_web_search_async(q: str) -> str:
    if aiohttp is None:
        return ""
    out_lines: list[str] = []
    ua = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
    }
    timeout = aiohttp.ClientTimeout(total=4.0)

    async def _fetch_wiki(session, lang: str, suffix: str) -> list[str]:
        found: list[str] = []
        api_url = (
            f"https://{lang}.wikipedia.org/w/api.php"
            f"?action=query&list=search&srsearch={quote_plus(f'{q} {suffix}')}&utf8=&format=json&srlimit=2"
        )
        try:
            async with session.get(api_url, headers=ua, allow_redirects=False) as resp:
                if resp.status != 200:
                    return found
                raw_bytes = await resp.content.read(_WEB_FETCH_MAX_BYTES)
                data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                return found
            for item in (data.get("query", {}).get("search") or []):
                title = str(item.get("title") or "").strip()
                snip = _html.unescape(re.sub(r"<[^>]+>", " ", str(item.get("snippet") or "")))
                snip = re.sub(r"\s+", " ", snip).strip()
                if snip and len(snip) >= 15:
                    found.append(f"[{lang.upper()}] {title}: {snip}"[:240])
        # NET_ERRORS + lỗi phân tích payload (API trả list/thiếu khóa/JSON cắt cụt) như hành vi cũ.
        except NET_ERRORS + (AttributeError, TypeError, json.JSONDecodeError) as e:
            _log.info("%s", f'[AUTO-LEARN-WEB] Wiki {lang} lỗi: {repr(e)[:120]}')
        return found

    async def _fetch_ddg(session) -> list[str]:
        found: list[str] = []
        url = f"https://html.duckduckgo.com/html/?q={quote_plus(f'{q} Nghịch Thủy Hàn')}"
        try:
            async with session.get(url, headers=ua) as resp:
                if resp.status != 200:
                    return found
                raw_bytes = await resp.content.read(_WEB_FETCH_MAX_BYTES)
                raw_html = raw_bytes.decode("utf-8", errors="replace")
            snips = re.findall(r'class="result__snippet[^"]*"[^>]*>(.*?)</(?:a|div)>', raw_html, flags=re.S)
            for s in snips[:3]:
                txt = _html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
                txt = re.sub(r"\s+", " ", txt).strip()
                if len(txt) >= 15:
                    found.append(txt[:240])
        except NET_ERRORS + (AttributeError, TypeError) as e:
            _log.info("%s", f'[AUTO-LEARN-WEB] DDG lỗi: {repr(e)[:120]}')
        return found

    async with aiohttp.ClientSession(timeout=timeout) as session:
        # return_exceptions=True: một ngôn ngữ lỗi không được làm mất kết quả ngôn ngữ còn lại.
        wiki_results = await asyncio.gather(
            _fetch_wiki(session, "vi", "Nghịch Thủy Hàn"),
            _fetch_wiki(session, "zh", "逆水寒"),
            return_exceptions=True,
        )
        for batch in wiki_results:
            if isinstance(batch, BaseException):
                _log.info("%s", f'[AUTO-LEARN-WEB] Bỏ qua 1 nguồn wiki lỗi: {batch!r}')
                continue
            for line in batch:
                if line not in out_lines:
                    out_lines.append(line)
        if not out_lines:
            for line in await _fetch_ddg(session):
                if line not in out_lines:
                    out_lines.append(line)

    return ("\n- ").join([""] + out_lines[:4]).strip() if out_lines else ""


async def auto_discover_knowledge_if_missing(
    query_text: str,
    context_text: str = "",
    speaker: str = "Hệ thống",
    has_media: bool = False,
) -> str:
    if not is_web_search_allowed(query_text, has_media=has_media):
        return ""
    clean_q = expand_search_query(query_text)
    if len(clean_q) < 4:
        return ""

    q_key = clean_q.lower()[:120]
    if len(_discover_locks) > 128:
        for k_old in [k for k, lk in list(_discover_locks.items()) if not lk.locked()][:64]:
            _discover_locks.pop(k_old, None)
    q_lock = _discover_locks.setdefault(q_key, asyncio.Lock())
    async with q_lock:
        def _web_search_and_extract() -> list[dict]:
            if types is None:
                return []
            ctx_part = ("\nNgữ cảnh tham khảo: " + context_text[:400]) if context_text else ""
            schema_hint = '[{"category": "meo_game", "subject": "Chủ đề - Map", "fact": "Hướng dẫn/kỳ ngộ/Nhân Gian/thân phận/tài nguyên/tuyệt kỹ, tọa độ (x,y) nếu có, NPC/điều kiện (<420 ký tự)"}]'
            prompt = (
                "Bạn là trợ lý tra cứu dữ liệu game Nghịch Thủy Hàn (Sword of Justice / 逆水寒). "
                "Hãy tìm thông tin chính xác về Kỳ ngộ, tọa độ (x, y), Nhân Gian, Hồng Trần, thân phận nghề nghiệp (câu cá, đào mỏ, hái thuốc, nấu ăn, bắt thú), khai thác tài nguyên, khám phá map, nội công và tuyệt kỹ. "
                "Chỉ lấy tọa độ/chi tiết có thật, KHÔNG tự bịa tọa độ. "
                "Trả về tối đa 5 mục JSON array thuần túy: "
                + schema_hint
                + ". Không có thì trả về []."
                + "\nTruy vấn: "
                + clean_q[:400]
                + ctx_part
            )
            clients = get_cached_gemini_clients()
            for key_idx, key_total, pool_client in clients[:min(4, len(clients))]:
                for model_name in FALLBACK_MODELS[:2]:
                    for use_search in (True, False):
                        try:
                            cfg = types.GenerateContentConfig(
                                tools=[{"google_search": {}}] if use_search else None,
                                temperature=0.15,
                                max_output_tokens=1000,
                            )
                            resp = pool_client.models.generate_content(
                                model=model_name,
                                contents=prompt,
                                config=cfg,
                            )
                            raw = (getattr(resp, "text", None) or "").strip()
                            if raw:
                                m = re.search(r"\[.*\]", raw, flags=re.DOTALL)
                                if m:
                                    parsed = json.loads(m.group(0))
                                    if isinstance(parsed, list):
                                        items = [x for x in parsed if isinstance(x, dict)]
                                        if items:
                                            return items
                        except Exception as exc:
                            err_s = repr(exc)
                            if "429" in err_s or "RESOURCE_EXHAUSTED" in err_s:
                                break
                            continue
                    else:
                        continue
                    break
            return []

        snip = await _public_web_search_async(clean_q)
        if snip and not context_text:
            context_text = snip[:1200]
        try:
            facts = await asyncio.wait_for(asyncio.to_thread(_web_search_and_extract), timeout=18.0)
        except (asyncio.TimeoutError, OSError, ValueError):
            facts = []

        if not facts and snip:
            facts = [{"category": "meo_game", "subject": clean_q[:45], "fact": snip[:420]}]

        if not facts or not isinstance(facts, list):
            return ""

        added = 0
        for item in facts[:5]:
            if not isinstance(item, dict):
                continue
            fact_txt = re.sub(r"\s+", " ", str(item.get("fact", "")).strip())
            if not is_clean_knowledge_fact(fact_txt):
                continue
            cat = str(item.get("category", "meo_game")).strip() or "meo_game"
            subj = str(item.get("subject", clean_q[:50])).strip() or clean_q[:50]
            ok = await asyncio.to_thread(upsert_knowledge_item, cat, subj, fact_txt, f"web_search:{speaker}")
            if ok:
                added += 1

        if added > 0:
            try:
                await asyncio.to_thread(sync_knowledge_to_drive_sync)
            except (OSError, ValueError, RuntimeError) as e:
                _log.info("%s", f'[AUTO-LEARN] Lỗi đồng bộ tri thức: {e}')

        stopwords = get_characters_config()["VN_STOPWORDS"]
        rel_out = await asyncio.to_thread(format_relevant_knowledge, clean_q, stopwords, 5)
        if rel_out:
            return rel_out
        direct_lines = []
        for it in facts[:5]:
            if isinstance(it, dict) and str(it.get("fact", "")).strip():
                direct_lines.append(f"- {str(it['fact']).strip()}")
        if direct_lines:
            return "\n".join(direct_lines)
        return snip or ""
