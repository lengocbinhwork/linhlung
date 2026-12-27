from shared.logger_setup import get_logger
from shared.errors import JSON_ERRORS
_log = get_logger("config")

import json
import os
from pathlib import Path
import threading
from typing import Any

try:
    from google import genai
except ImportError:
    genai = None  # Cho phép import config khi kiểm tra môi trường chưa cài google-genai  # type: ignore[assignment]


def _load_dotenv_once():
    env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    if not os.path.exists(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as ef:
            for raw in ef:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except (OSError, UnicodeDecodeError, ValueError) as _env_err:
        _log.info("%s", f'[CONFIG] Cảnh báo đọc .env: {_env_err}')


_load_dotenv_once()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
KY_NGO_DIR = os.path.join(DATA_DIR, "ky_ngo")
NHAN_GIAN_DIR = os.path.join(DATA_DIR, "nhan_gian")
THANH_TUU_DIR = os.path.join(DATA_DIR, "thanh_tuu")
THAM_HIEM_DIR = os.path.join(DATA_DIR, "tham_hiem")
COT_TRUYEN_DIR = os.path.join(DATA_DIR, "cot_truyen")
DAU_CHAN_DIR = os.path.join(DATA_DIR, "dau_chan")
PHONG_VAT_DIR = os.path.join(DATA_DIR, "phong_vat")
NGHE_NGHIEP_DIR = os.path.join(DATA_DIR, "nghe_nghiep")

#: Thư mục dữ liệu JSON cho 8 mục tra cứu (cùng schema ``map/aliases/quests``).
LOOKUP_DATA_DIRS: dict[str, str] = {
    "ky_ngo": KY_NGO_DIR,
    "nhan_gian": NHAN_GIAN_DIR,
    "thanh_tuu": THANH_TUU_DIR,
    "tham_hiem": THAM_HIEM_DIR,
    "cot_truyen": COT_TRUYEN_DIR,
    "dau_chan": DAU_CHAN_DIR,
    "phong_vat": PHONG_VAT_DIR,
    "nghe_nghiep": NGHE_NGHIEP_DIR,
}
LOG_DIR = os.getenv("LOG_DIR", os.path.join(BASE_DIR, "chat_logs"))

GUILD_ROLES_FILE = os.path.join(DATA_DIR, "guild_roles.json")
CHARACTERS_FILE = os.path.join(DATA_DIR, "characters.json")
EVENTS_DATA_FILE = os.path.join(DATA_DIR, "events_data.json")
EMOTION_MEDIA_FILE = os.path.join(DATA_DIR, "emotion_media.json")
CHANNELS_CONFIG_FILE = os.path.join(DATA_DIR, "channels_config.json")
SECTS_ROLES_FILE = os.path.join(DATA_DIR, "sects_roles.json")
ACTIVITY_ROLES_FILE = os.path.join(DATA_DIR, "activity_roles.json")
SHOP_ITEMS_FILE = os.path.join(DATA_DIR, "shop_items.json")
CUSTOM_MEDIA_DIR = os.path.join(DATA_DIR, "custom_media")
DB_PATH = os.getenv("DB_PATH", os.path.join(DATA_DIR, "linhlung_memory.db"))
BACKUP_DIR = os.getenv("BACKUP_DIR", os.path.join(BASE_DIR, "backups"))
KNOWLEDGE_SNAPSHOT_FILE = os.getenv(
    "KNOWLEDGE_SNAPSHOT_FILE",
    os.path.join(DATA_DIR, "learned_knowledge_snapshot.json"),
)
LEGACY_KNOWLEDGE_FILE = os.getenv("KNOWLEDGE_FILE", os.path.join(BASE_DIR, "learned_knowledge.json"))
LEGACY_MEMORY_FILE = os.getenv("MEMORY_FILE", os.path.join(BASE_DIR, "memory_state.json"))

JESSICA_BOT_TOKEN = os.getenv("JESSICA_BOT_TOKEN", "").strip()
AYIN_BOT_TOKEN = os.getenv("AYIN_BOT_TOKEN", "").strip()
LINHLUNG_BOT_TOKEN = os.getenv("LINHLUNG_BOT_TOKEN", "").strip()
DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "").strip() or LINHLUNG_BOT_TOKEN or JESSICA_BOT_TOKEN or AYIN_BOT_TOKEN
def _env_int(key: str, default: int = 0) -> int:
    raw = (os.getenv(key, str(default)) or str(default)).strip()
    return int(raw) if raw.isdigit() else default


# Kênh chính (#TIÊN PHỦ SINH HOẠT)
WATCH_CHANNEL_ID = _env_int("WATCH_CHANNEL_ID", 1576380046506205194)
if WATCH_CHANNEL_ID in (0, 1579488564004130977):
    _log.info("%s", f'[CONFIG] WATCH_CHANNEL_ID={WATCH_CHANNEL_ID} đã cũ/trống -> chuyển sang 1576380046506205194 (Trà quán luận đạo).')
    WATCH_CHANNEL_ID = 1576380046506205194
HOLIDAY_CHANNEL_ID = _env_int("HOLIDAY_CHANNEL_ID", 1576380046506205194)  # Kênh gửi chúc mừng lễ Tết            # Chat chung (thành viên)
HALL_OF_FAME_CHANNEL_ID = _env_int("HALL_OF_FAME_CHANNEL_ID", 1576380378313134340)  # Đài vinh danh
AI_TEAM_CHANNEL_ID = _env_int("AI_TEAM_CHANNEL_ID", 1586623298182320339)        # Tổ đội AI (bot chat)
# Kênh hệ thống
BOT_LOG_CHANNEL_ID = _env_int("BOT_LOG_CHANNEL_ID", 1576386745514197152)
ADMIN_CMD_CHANNEL_ID = _env_int("ADMIN_CMD_CHANNEL_ID", 1576471010553626624)
# #NGHÊNH KHÁCH ĐƯỜNG
WELCOME_CHANNEL_ID = _env_int("WELCOME_CHANNEL_ID", 1576369255773904937)
REGISTER_CHANNEL_ID = _env_int("REGISTER_CHANNEL_ID", 1576458271898730566)  # Nhập môn báo danh (khai báo tên ingame)
SECT_CHANNEL_ID = _env_int("SECT_CHANNEL_ID", 1576369357594951730)          # Lưu phái đường (8 nút lưu phái)
# #LINH LUNG TRỌNG ĐỊA
RULES_CHANNEL_ID = _env_int("RULES_CHANNEL_ID", 1576372825072210000)
ANNOUNCEMENT_CHANNEL_ID = _env_int("ANNOUNCEMENT_CHANNEL_ID", 1576376217110585524)
LIBRARY_CHANNEL_ID = _env_int("LIBRARY_CHANNEL_ID", 1576467921037824150)
MEDIA_CONTRIB_CHANNEL_ID = _env_int("MEDIA_CONTRIB_CHANNEL_ID", 1581511928252211220)
GOSSIP_CHANNEL_ID = _env_int("GOSSIP_CHANNEL_ID", 1578032822860521523)
# Kênh Tra Cứu (tuỳ chọn): nơi ghim bảng Tra Cứu. 0 = dùng kênh nơi gọi /setup_lookup_panel
LOOKUP_CHANNEL_ID = _env_int("LOOKUP_CHANNEL_ID", 0)
GOSSIP_CHANNEL_NAME = (os.getenv("GOSSIP_CHANNEL_NAME", "Giải trí đường") or "Giải trí đường").strip()
if GOSSIP_CHANNEL_NAME.isdigit():
    _log.info("%s", f"[CONFIG] GOSSIP_CHANNEL_NAME={GOSSIP_CHANNEL_NAME} là ID số thay vì tên kênh -> dùng 'Giải trí đường'.")
    GOSSIP_CHANNEL_NAME = "Giải trí đường"


GEMINI_API_KEY_1 = os.getenv("GEMINI_API_KEY_1", "").strip()
GEMINI_API_KEY_2 = os.getenv("GEMINI_API_KEY_2", "").strip()

GDRIVE_CREDENTIALS_FILE = os.getenv("GDRIVE_CREDENTIALS_FILE", os.path.join(BASE_DIR, "gdrive_credentials_3.json"))
GDRIVE_FOLDER_ID = os.getenv("GDRIVE_FOLDER_ID", "").strip()
GDRIVE_AUTH_MODE = os.getenv("GDRIVE_AUTH_MODE", "auto").strip().lower()
GDRIVE_OAUTH_TOKEN_FILE = os.getenv("GDRIVE_OAUTH_TOKEN_FILE", os.path.join(BASE_DIR, "token.json"))
DRIVE_UPLOAD_INTERVAL_SEC = int(os.getenv("DRIVE_UPLOAD_INTERVAL_SEC", "1800"))
RESTORE_LOG_DAYS = int(os.getenv("RESTORE_LOG_DAYS", "14"))

FORBIDDEN_UPLOAD_NAMES = {
    ".env",
    "token.json",
    "gdrive_credentials_3.json",
    ".code_sync_state.json",
    ".data_sync_state.json",
}
_EXCLUDED_CODE_FILES = {"test_gemini_keys.py"}
CODE_WATCH_FILES = sorted(
    f.relative_to(BASE_DIR).as_posix()
    for f in Path(BASE_DIR).rglob("*.py")
    if f.is_file()
    and f.name not in _EXCLUDED_CODE_FILES
    and f.name not in FORBIDDEN_UPLOAD_NAMES
    and not any(part in ("tests", "scripts", "__pycache__", ".venv", "venv", "backups") for part in f.relative_to(BASE_DIR).parts)
)
#: Hậu tố tệp trạng thái runtime (Persistent View đã đăng/ghim) — mỗi máy một khác,
#: đã nằm trong .gitignore, không được đồng bộ lên Drive hay đóng gói bàn giao.
RUNTIME_STATE_SUFFIX = "_state.json"
DATA_SYNC_FILES = sorted(
    f.relative_to(BASE_DIR).as_posix()
    for f in Path(DATA_DIR).rglob("*.json")
    if f.is_file()
    and f.name not in FORBIDDEN_UPLOAD_NAMES
    and not f.name.endswith(RUNTIME_STATE_SUFFIX)
)
CODE_SYNC_STATE_FILE = os.getenv("CODE_SYNC_STATE_FILE", os.path.join(BASE_DIR, ".code_sync_state.json"))
DATA_SYNC_STATE_FILE = os.getenv("DATA_SYNC_STATE_FILE", os.path.join(BASE_DIR, ".data_sync_state.json"))
CODE_WATCH_INTERVAL_SEC = int(os.getenv("CODE_WATCH_INTERVAL_SEC", "60"))

MAX_KNOWLEDGE_ITEMS = int(os.getenv("MAX_KNOWLEDGE_ITEMS", "200"))
MAX_LOG_FILES_TO_SCAN = int(os.getenv("MAX_LOG_FILES_TO_SCAN", "10"))
MAX_LOG_LINES_PER_FILE = int(os.getenv("MAX_LOG_LINES_PER_FILE", "400"))

MAX_IMAGES_PER_MESSAGE = int(os.getenv("MAX_IMAGES_PER_MESSAGE", "3"))
MAX_IMAGE_BYTES = int(os.getenv("MAX_IMAGE_BYTES", str(5 * 1024 * 1024)))
MAX_LINKS_PER_MESSAGE = int(os.getenv("MAX_LINKS_PER_MESSAGE", "2"))
LINK_FETCH_TIMEOUT_SEC = int(os.getenv("LINK_FETCH_TIMEOUT_SEC", "10"))
MAX_LINK_RAW_BYTES = int(os.getenv("MAX_LINK_RAW_BYTES", str(512 * 1024)))
MAX_LINK_TEXT_CHARS = int(os.getenv("MAX_LINK_TEXT_CHARS", "3500"))

_raw_admin_ids = (os.getenv("ADMIN_USER_IDS", "1540727350851805184") or "").strip()
ADMIN_USER_IDS: set[int] = set()
for _part in _raw_admin_ids.replace(";", ",").split(","):
    _part = _part.strip()
    if _part.isdigit():
        ADMIN_USER_IDS.add(int(_part))
if not ADMIN_USER_IDS:
    ADMIN_USER_IDS = {1540727350851805184}

SYNC_ADMIN_ROLE_KEYWORDS = (
    "quản trị",
    "admin",
    "quản lý",
    "điều hành",
    "bang chủ",
    "phó bang",
    "đường chủ",
    "quân cơ",
    "phong chủ",
    "các chủ",
)

INTERVAL_MINUTES = int(os.getenv("INTERVAL_MINUTES", "22"))
TURNS_PER_SESSION = int(os.getenv("TURNS_PER_SESSION", "10"))
REPLY_COOLDOWN_SEC = 0
ACTIVE_HOUR_START = int(os.getenv("ACTIVE_HOUR_START", "5"))
ACTIVE_HOUR_END = int(os.getenv("ACTIVE_HOUR_END", "23"))
UNMENTIONED_REPLY_CHANCE = float(os.getenv("UNMENTIONED_REPLY_CHANCE", "0.35"))
RANDOM_CHAT_CHANCE = float(os.getenv("RANDOM_CHAT_CHANCE", "0.55"))
RANDOM_CHAT_COOLDOWN_SEC = int(os.getenv("RANDOM_CHAT_COOLDOWN_SEC", "10"))
FOLLOWUP_WINDOW_SEC = int(os.getenv("FOLLOWUP_WINDOW_SEC", "300"))
AUTOCHAT_DAY_MULTIPLIER = float(os.getenv("AUTOCHAT_DAY_MULTIPLIER", "1.0"))
DAYCHAT_MAX_PER_CHAR = int(os.getenv("DAYCHAT_MAX_PER_CHAR", "20"))
DAYCHAT_WINDOW_HOURS = float(os.getenv("DAYCHAT_WINDOW_HOURS", "3.0"))
MAX_HISTORY_LEN = int(os.getenv("MAX_HISTORY_LEN", "50"))

MODEL_ID = os.getenv("MODEL_ID", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
_env_fallback_models = [
    x.strip() for x in os.getenv("GEMINI_FALLBACK_MODELS", "").split(",") if x.strip()
]
_raw_fallback_models = [
    MODEL_ID,
    *_env_fallback_models,
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]
FALLBACK_MODELS: list[str] = []
for _m in _raw_fallback_models:
    _m_clean = str(_m or "").strip()
    if _m_clean and _m_clean not in FALLBACK_MODELS:
        FALLBACK_MODELS.append(_m_clean)

HOLIDAY_STATE_FILE = (os.getenv("HOLIDAY_STATE_FILE") or "").strip() or os.path.join(BASE_DIR, "holiday_sent.json")
REMINDER_STATE_FILE = (os.getenv("REMINDER_STATE_FILE") or "").strip() or os.path.join(BASE_DIR, "reminder_sent.json")

# ==============================================================================
# GEMINI CLIENT POOL
# ==============================================================================
_env_bkeys = [x.strip() for x in os.getenv("GEMINI_BACKUP_KEYS", "").split(",") if x.strip()]
BACKUP_GEMINI_KEYS = _env_bkeys if _env_bkeys else []

ALL_GEMINI_KEYS: list[str] = []
for _k in [GEMINI_API_KEY_1, GEMINI_API_KEY_2, *BACKUP_GEMINI_KEYS]:
    if isinstance(_k, str):
        _kc = _k.strip()
        if _kc and not _kc.startswith("YOUR_") and _kc not in ALL_GEMINI_KEYS:
            ALL_GEMINI_KEYS.append(_kc)


def _build_genai_client(api_key: str):
    if genai is None or not api_key or api_key.startswith("YOUR_"):
        return None
    try:
        return genai.Client(api_key=api_key)
    except Exception:
        return None


client_1 = _build_genai_client(GEMINI_API_KEY_1)
client_2 = _build_genai_client(GEMINI_API_KEY_2)

_CACHED_CLIENT_POOL: list[tuple[int, int, Any]] = []
if genai is not None:
    for _idx, _k in enumerate(ALL_GEMINI_KEYS):
        _cli = _build_genai_client(_k)
        if _cli is not None:
            _CACHED_CLIENT_POOL.append((_idx + 1, len(ALL_GEMINI_KEYS), _cli))


def get_cached_gemini_clients(extra_keys: list[str] | tuple[str, ...] = ()) -> list[tuple[int, int, Any]]:
    if not extra_keys or genai is None:
        return list(_CACHED_CLIENT_POOL)
    existing_keys = set(ALL_GEMINI_KEYS)
    merged = list(_CACHED_CLIENT_POOL)
    for _ek in extra_keys:
        if isinstance(_ek, str):
            _ekc = _ek.strip()
            if _ekc and not _ekc.startswith("YOUR_") and _ekc not in existing_keys:
                existing_keys.add(_ekc)
                _cli = _build_genai_client(_ekc)
                if _cli is not None:
                    merged.append((len(merged) + 1, len(merged) + 1, _cli))
    total = len(merged)
    return [(i + 1, total, item[2]) for i, item in enumerate(merged)]


# ==============================================================================
# HOT-RELOAD DỮ LIỆU TĨNH TỪ data/*.json THEO MTIME + CHỐNG LỖI CÚ PHÁP
# ==============================================================================
_JSON_CACHE: dict[str, dict[str, Any]] = {}
_JSON_CACHE_LOCK = threading.Lock()


def _load_json_hot(filepath: str, default: dict[str, Any]) -> dict[str, Any]:
    with _JSON_CACHE_LOCK:
        cached = _JSON_CACHE.get(filepath)
        try:
            mtime = os.path.getmtime(filepath)
        except OSError:
            return cached["data"] if cached else default

        if cached and cached["mtime"] == mtime:
            return cached["data"]

        try:
            with open(filepath, "r", encoding="utf-8") as f:
                parsed = json.load(f)
            if not isinstance(parsed, dict):
                raise ValueError(f"JSON root phải là object: {filepath}")
            _JSON_CACHE[filepath] = {"mtime": mtime, "data": parsed}
            return parsed
        except JSON_ERRORS as e:
            _log.info("%s", f'[CONFIG-HOTLOAD] Lỗi đọc {filepath} (giữ bản cũ): {e}')
            return cached["data"] if cached else default


def _resolve_webhook(env_keys: list[str] | tuple[str, ...]) -> str:
    for ek in env_keys:
        val = os.getenv(str(ek), "").strip()
        if val and not val.startswith("YOUR_"):
            return val
    return ""


def get_characters_config() -> dict[str, Any]:
    raw = _load_json_hot(CHARACTERS_FILE, {})
    chars_raw = raw.get("characters", {})
    resolved_chars: dict[str, dict[str, Any]] = {}
    for ck in ("char_1", "char_2"):
        c = chars_raw.get(ck, {})
        env_keys = c.get("webhook_env_keys") or (
            ["JESSICA_WEBHOOK_URL", "WEBHOOK_1_URL"] if ck == "char_1" else ["AYIN_WEBHOOK_URL", "WEBHOOK_2_URL"]
        )
        resolved_chars[ck] = {
            "name": str(c.get("name") or ("Jessica" if ck == "char_1" else "Mị Tỷ")),
            "gender": str(c.get("gender") or "female"),
            "prompt": str(c.get("prompt") or ""),
            "patterns": list(
                c.get("patterns")
                or (
                    [r"\bjessica\b", r"\bchar_1\b"]
                    if ck == "char_1"
                    else [r"\bmị tỷ\b", r"\bmi ty\b", "hóa cốt mị", "hoa cot mi", r"\bchar_2\b"]
                )
            ),
            "webhook": _resolve_webhook(env_keys),
            "api_key": "",
            "client": client_1 if ck == "char_1" else client_2,
            "independent_thinking": bool(c.get("independent_thinking", True)),
            "temperature": float(c.get("temperature", 0.8 if ck == "char_1" else 0.68)),
            "guide_temperature": float(c.get("guide_temperature", 0.65 if ck == "char_1" else 0.55)),
            "thinking_budget": int(c.get("thinking_budget", 0) or 0),
            "guide_thinking_budget": int(c.get("guide_thinking_budget", 512 if ck == "char_1" else 1024) or 0),
            "thought_style": str(c.get("thought_style") or ""),
        }
    return {
        "characters": resolved_chars,
        "TOPICS": list(raw.get("TOPICS") or []),
        "OPENING_ANGLES": list(raw.get("OPENING_ANGLES") or []),
        "EXPLICIT_LEARN_KEYWORDS": tuple(raw.get("EXPLICIT_LEARN_KEYWORDS") or ()),
        "LEARNING_HINT_KEYWORDS": tuple(raw.get("LEARNING_HINT_KEYWORDS") or ()),
        "GUIDE_KEYWORDS": tuple(raw.get("GUIDE_KEYWORDS") or ()),
        "HISTORY_QUERY_KEYWORDS": tuple(raw.get("HISTORY_QUERY_KEYWORDS") or ()),
        "VN_STOPWORDS": set(raw.get("VN_STOPWORDS") or ()),
        "SYNONYM_MAP": dict(raw.get("SYNONYM_MAP") or {}),
        "RESPECTED_USER_IDS": {int(x) for x in (raw.get("RESPECTED_USER_IDS") or []) if str(x).isdigit()},
    }


def get_events_data() -> dict[str, Any]:
    return _load_json_hot(
        EVENTS_DATA_FILE,
        {
            "bangchien": {
                "role_id": 1576218045251067934,
                "weekday": 5,
                "start_hour": 19,
                "start_minute": 55,
                "chat_duration_sec": 300,
            },
            "holiday_greeting_role_id": 1576218045251067934,
            "holiday_active_duration_sec": 120,
            "reminder_active_duration_sec": 30,
            "GUILD_REMINDER_EVENTS": [],
            "HOLIDAY_EVENTS": [],
        },
    )


def get_emotion_media_data() -> dict[str, Any]:
    return _load_json_hot(EMOTION_MEDIA_FILE, {"settings": {}, "emotions": {}})


def get_guild_roles_data() -> dict[str, Any]:
    return _load_json_hot(GUILD_ROLES_FILE, {"guild_roles": {}})


def get_channels_config() -> dict[str, Any]:
    return _load_json_hot(CHANNELS_CONFIG_FILE, {"channels": {}})


def get_sects_roles_config() -> dict[str, Any]:
    return _load_json_hot(SECTS_ROLES_FILE, {"sects": []})


def get_activity_roles_config() -> dict[str, Any]:
    return _load_json_hot(ACTIVITY_ROLES_FILE, {"tiers": [], "cooldown_sec_per_msg": 8, "xp_min_per_msg": 15, "xp_max_per_msg": 25})


def get_shop_items_config() -> dict[str, Any]:
    return _load_json_hot(SHOP_ITEMS_FILE, {"tools": [], "fish": [], "ores": []})


def get_channel_policy(channel_id: int) -> dict[str, Any]:
    channels = get_channels_config().get("channels") or {}
    return dict(channels.get(str(channel_id)) or {})


def get_managed_channel_ids() -> dict[str, int]:
    return {
        "bot_log": BOT_LOG_CHANNEL_ID,
        "admin_cmd": ADMIN_CMD_CHANNEL_ID,
        "welcome": WELCOME_CHANNEL_ID,
        "sect": SECT_CHANNEL_ID,
        "register": REGISTER_CHANNEL_ID,
        "rules": RULES_CHANNEL_ID,
        "announcement": ANNOUNCEMENT_CHANNEL_ID,
        "library": LIBRARY_CHANNEL_ID,
        "media_contrib": MEDIA_CONTRIB_CHANNEL_ID,
        "gossip": GOSSIP_CHANNEL_ID,
        "lookup": LOOKUP_CHANNEL_ID,
        "main_chat": WATCH_CHANNEL_ID,
        "hall_of_fame": HALL_OF_FAME_CHANNEL_ID,
        "ai_team": AI_TEAM_CHANNEL_ID,
    }


_KY_NGO_CACHE: dict[str, Any] = {"sig": None, "data": []}
_NHAN_GIAN_CACHE: dict[str, Any] = {"sig": None, "data": []}
#: Cache dùng chung cho 6 thư mục mới (và mọi thư mục nạp qua load_lookup_json_dir).
_LOOKUP_JSON_CACHE: dict[str, dict[str, Any]] = {}


def load_lookup_json_dir(folder: str) -> list[dict[str, Any]]:
    """Nạp toàn bộ ``*.json`` trong một thư mục tra cứu theo schema chung.

    Schema mỗi tệp: ``{"map": str, "aliases": list[str], "quests": list[dict]}``.
    ``folder`` nhận đường dẫn tuyệt đối hoặc tên thư mục con trong ``data/``.
    Có cache theo mtime; lỗi JSON ở một tệp chỉ bỏ qua tệp đó (không làm sập mục).
    """
    raw = str(folder or "").strip()
    if not raw:
        return []
    path = raw if os.path.isabs(raw) else os.path.join(DATA_DIR, raw)
    path = os.path.abspath(path)
    try:
        files = sorted(fn for fn in os.listdir(path) if fn.lower().endswith(".json"))
    except OSError:
        return []
    sig: list[tuple[str, float]] = []
    for fn in files:
        try:
            sig.append((fn, os.path.getmtime(os.path.join(path, fn))))
        except OSError:
            continue
    sig_tuple = tuple(sig)
    with _JSON_CACHE_LOCK:
        cached = _LOOKUP_JSON_CACHE.get(path)
        if cached and cached.get("sig") == sig_tuple:
            return list(cached.get("data") or [])
    loaded: list[dict[str, Any]] = []
    tag = os.path.basename(path).upper() or "LOOKUP"
    for fn, _ in sig_tuple:
        fp = os.path.join(path, fn)
        try:
            with open(fp, "r", encoding="utf-8") as f:
                parsed = json.load(f)
        except (OSError, json.JSONDecodeError, ValueError) as e:
            _log.info("%s", f"[{tag}] Bỏ qua file lỗi JSON {fn}: {e}")
            continue
        if isinstance(parsed, dict) and parsed.get("map"):
            loaded.append(parsed)
    with _JSON_CACHE_LOCK:
        _LOOKUP_JSON_CACHE[path] = {"sig": sig_tuple, "data": loaded}
    return list(loaded)


def get_ky_ngo_data() -> list[dict[str, Any]]:
    if not os.path.isdir(KY_NGO_DIR):
        return []
    try:
        files = sorted(fn for fn in os.listdir(KY_NGO_DIR) if fn.lower().endswith(".json"))
    except OSError:
        return []
    sig = []
    for fn in files:
        fp = os.path.join(KY_NGO_DIR, fn)
        try:
            sig.append((fn, os.path.getmtime(fp)))
        except OSError:
            continue
    sig_tuple = tuple(sig)
    with _JSON_CACHE_LOCK:
        if _KY_NGO_CACHE.get("sig") == sig_tuple:
            return list(_KY_NGO_CACHE.get("data") or [])
    loaded: list[dict[str, Any]] = []
    for fn, _ in sig_tuple:
        fp = os.path.join(KY_NGO_DIR, fn)
        try:
            with open(fp, "r", encoding="utf-8") as f:
                parsed = json.load(f)
            if isinstance(parsed, dict) and parsed.get("map"):
                loaded.append(parsed)
        except (OSError, json.JSONDecodeError, ValueError) as e:
            _log.info("%s", f'[KY-NGO] Bỏ qua file lỗi JSON {fn}: {e}')
    with _JSON_CACHE_LOCK:
        _KY_NGO_CACHE["sig"] = sig_tuple
        _KY_NGO_CACHE["data"] = loaded
    return list(loaded)


def get_nhan_gian_data() -> list[dict[str, Any]]:
    if not os.path.isdir(NHAN_GIAN_DIR):
        return []
    try:
        files = sorted(fn for fn in os.listdir(NHAN_GIAN_DIR) if fn.lower().endswith(".json"))
    except OSError:
        return []
    sig = []
    for fn in files:
        fp = os.path.join(NHAN_GIAN_DIR, fn)
        try:
            sig.append((fn, os.path.getmtime(fp)))
        except OSError:
            continue
    sig_tuple = tuple(sig)
    with _JSON_CACHE_LOCK:
        if _NHAN_GIAN_CACHE.get("sig") == sig_tuple:
            return list(_NHAN_GIAN_CACHE.get("data") or [])
    loaded: list[dict[str, Any]] = []
    for fn, _ in sig_tuple:
        fp = os.path.join(NHAN_GIAN_DIR, fn)
        try:
            with open(fp, "r", encoding="utf-8") as f:
                parsed = json.load(f)
            if isinstance(parsed, dict) and parsed.get("map"):
                loaded.append(parsed)
        except (OSError, json.JSONDecodeError, ValueError) as e:
            _log.info("%s", f'[NHAN-GIAN] Bỏ qua file lỗi JSON {fn}: {e}')
    with _JSON_CACHE_LOCK:
        _NHAN_GIAN_CACHE["sig"] = sig_tuple
        _NHAN_GIAN_CACHE["data"] = loaded
    return list(loaded)


def reload_all_static_configs() -> dict[str, Any]:
    with _JSON_CACHE_LOCK:
        _JSON_CACHE.clear()
        _KY_NGO_CACHE["sig"] = None
        _KY_NGO_CACHE["data"] = []
        _NHAN_GIAN_CACHE["sig"] = None
        _NHAN_GIAN_CACHE["data"] = []
        _LOOKUP_JSON_CACHE.clear()
    return {
        "characters": len(get_characters_config().get("characters", {})),
        "events": len(get_events_data().get("GUILD_REMINDER_EVENTS", [])),
        "holidays": len(get_events_data().get("HOLIDAY_EVENTS", [])),
        "roles": len(get_guild_roles_data().get("guild_roles", {})),
        "emotion_groups": len(get_emotion_media_data().get("emotions", {})),
        "channels": len(get_channels_config().get("channels", {})),
    }

# ID vai trò mặc định cho thông báo/chào mừng (đọc từ .env nếu có)
BANG_CHIEN_ROLE_ID = _env_int("BANG_CHIEN_ROLE_ID", 1576218045251067934)
ADMIN_LEADER_ROLE_IDS = (
    _env_int("ROLE_CAC_CHU_ID", 1576214977767809186),
    _env_int("ROLE_PHO_CAC_CHU_ID", 1576215327514169485),
    _env_int("ROLE_PHONG_CHU_ID", 1576217199079596153),
)
