"""Bản đồ key tiền tệ "Nghịch Thủy Hàn" ↔ cột SQLite (tầng đáy, không import nội bộ).

Bản nâng cấp v17–v61 đổi tên 5 loại tiền trong mã nguồn nhưng **giữ nguyên 100%**
tên cột của bảng ``economy_wallets`` để không phải migration schema:

    | Key mới       | Viết tắt | Key cũ | Cột SQLite |
    |---------------|----------|--------|------------|
    | nganphieu     | np       | xu     | balance    |
    | xu            | xu       | ticket | tickets    |
    | vanngockhoa   | vnk      | orbs   | orbs       |
    | vanngocmay    | vnm      | ruby   | rubies     |
    | vanngocnap    | vnn      | kct    | kct        |

Mọi key nội bộ tuyệt đối không dùng dấu gạch dưới ``_`` (quy ước lệnh ``s``/``S``).
"""
from __future__ import annotations

CURRENCY_COLUMNS: dict[str, str] = {
    "nganphieu": "balance",
    "xu": "tickets",
    "vanngockhoa": "orbs",
    "vanngocmay": "rubies",
    "vanngocnap": "kct",
}

CURRENCY_ABBRS: dict[str, str] = {
    "nganphieu": "np",
    "xu": "xu",
    "vanngockhoa": "vnk",
    "vanngocmay": "vnm",
    "vanngocnap": "vnn",
}

CURRENCY_LABELS: dict[str, str] = {
    "nganphieu": "Ngân phiếu",
    "xu": "Xu",
    "vanngockhoa": "Văn ngọc khóa",
    "vanngocmay": "Văn ngọc mây",
    "vanngocnap": "Văn ngọc nạp",
}

# Chỉ dùng để đọc dữ liệu cũ đã ghi vào DB (pending_bets.currency, bản ghi log...).
# "xu" không nằm ở đây vì "xu" đã là key MỚI (cột tickets).
LEGACY_KEY_MAP: dict[str, str] = {
    "ticket": "xu",
    "tickets": "xu",
    "ve": "xu",
    "vé": "xu",
    "orb": "vanngockhoa",
    "orbs": "vanngockhoa",
    "ruby": "vanngocmay",
    "rubies": "vanngocmay",
    "kct": "vanngocnap",
    "gem": "vanngocnap",
    "kimcuong": "vanngocnap",
    "kimcuongtim": "vanngocnap",
}

# Bản đồ chuyển dữ liệu cũ -> key mới (dùng cho migration giá trị trong DB).
LEGACY_DB_KEY_MAP: dict[str, str] = {
    "xu": "nganphieu",
    "ticket": "xu",
    "tickets": "xu",
    "orbs": "vanngockhoa",
    "orb": "vanngockhoa",
    "ruby": "vanngocmay",
    "rubies": "vanngocmay",
    "kct": "vanngocnap",
    "gem": "vanngocnap",
}


def column_for(key: str) -> str | None:
    """Trả về tên cột SQLite của một key tiền tệ (chấp nhận cả key cũ)."""
    tok = str(key or "").strip().lower()
    if tok in CURRENCY_COLUMNS:
        return CURRENCY_COLUMNS[tok]
    legacy = LEGACY_KEY_MAP.get(tok)
    return CURRENCY_COLUMNS.get(legacy) if legacy else None


def normalize_key(key: str) -> str | None:
    """Chuẩn hóa key/viết tắt/key cũ về key mới; ``None`` nếu không hợp lệ."""
    tok = str(key or "").strip().lower()
    if tok in CURRENCY_COLUMNS:
        return tok
    return LEGACY_KEY_MAP.get(tok)


def migrate_legacy_key(value: str) -> str:
    """Chuyển giá trị key cũ lưu trong DB sang key mới (giữ nguyên nếu đã là key mới)."""
    tok = str(value or "").strip().lower()
    return LEGACY_DB_KEY_MAP.get(tok, tok)

#: Trần tuyệt đối cho mọi số tiền nhập từ người dùng (1 triệu tỷ).
#: SQLite INTEGER là int64 (≈9,22e18) nên giá trị lớn hơn có thể làm ``OverflowError``
#: khi bind tham số, hoặc bị SQLite âm thầm chuyển thành REAL (mất chính xác tiền tệ).
MAX_TOKEN_AMOUNT = 10**15


def clamp_amount(value: int | float | str, *, ceiling: int = MAX_TOKEN_AMOUNT) -> int | None:
    """Chuẩn hoá một số tiền đã parse: ``None`` nếu <= 0 hoặc vượt trần an toàn."""
    try:
        val = int(value)
    except (TypeError, ValueError):
        return None
    if val <= 0 or val > ceiling:
        return None
    return val
