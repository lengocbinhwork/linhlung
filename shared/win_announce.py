"""Thông báo **thắng lớn / jackpot** công khai (ngoại lệ duy nhất của bảng ẩn).

Các bảng Persistent View trả mọi kết quả bằng tin **ephemeral**. Riêng khoảnh khắc
thắng lớn cần cả kênh biết để tạo không khí, nên module này gom phần phát hiện +
đăng tin công khai (tự xoá sau 15 phút) về một chỗ, dùng chung cho Tài Xỉu và các
phiên minigame trong `community/game_panels.py`.

Không import nghiệp vụ để tránh vòng lặp import; chỉ phụ thuộc `shared`.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from shared.errors import DISCORD_ERRORS
from shared.interaction_shim import PUBLIC_DELETE_AFTER
from shared.logger_setup import get_logger

_log = get_logger("win_announce")

#: Mức lợi nhuận (Ngân phiếu) tối thiểu để được coi là "thắng lớn".
BIG_WIN_MIN = 50_000
#: Số dòng thắng tối đa hiển thị trong tin công khai.
MAX_WIN_LINES = 5

_AMOUNT_RE = re.compile(r"\+\s*([0-9][0-9.,]*)")


def _parse_amount(raw: str) -> int:
    digits = re.sub(r"[^0-9]", "", str(raw or ""))
    return int(digits) if digits else 0


def biggest_win(lines: Iterable[Any]) -> int:
    """Trả về mức lợi nhuận lớn nhất trong các dòng tổng kết (0 nếu không có)."""
    best = 0
    for line in lines or ():
        text = str(line or "")
        for match in _AMOUNT_RE.finditer(text):
            best = max(best, _parse_amount(match.group(1)))
    return best


def is_big_win(lines: Iterable[Any], *, threshold: int = BIG_WIN_MIN) -> bool:
    """``True`` nếu có ít nhất một dòng lãi ≥ ``threshold``."""
    return biggest_win(lines) >= max(1, int(threshold or BIG_WIN_MIN))


def build_big_win_text(lines: Iterable[Any], *, game_label: str, round_id: str = "") -> str:
    """Soạn tin công khai gọn: tiêu đề + tối đa 5 dòng thắng."""
    wins = [str(x) for x in (lines or ()) if "🏆" in str(x)]
    head = f"🎉 **JACKPOT {str(game_label or '').strip().upper()}**"
    if round_id:
        head += f" — phiên `{round_id}`"
    body = "\n".join(wins[:MAX_WIN_LINES]) or "• Có người vừa thắng lớn!"
    return f"{head}\n{body}\n*Tin tự xoá sau 15 phút.*"


async def announce_big_win(
    channel: Any,
    lines: Iterable[Any],
    *,
    game_label: str,
    round_id: str = "",
    threshold: int = BIG_WIN_MIN,
    delete_after: int = PUBLIC_DELETE_AFTER,
) -> bool:
    """Đăng tin jackpot **công khai** vào ``channel`` nếu đủ ngưỡng.

    Trả ``True`` khi đã đăng. Không bao giờ raise để không làm hỏng phiên game.
    """
    if channel is None or not hasattr(channel, "send"):
        return False
    if not is_big_win(lines, threshold=threshold):
        return False
    text = build_big_win_text(lines, game_label=game_label, round_id=round_id)
    try:
        await channel.send(text[:1900], delete_after=int(delete_after))
        return True
    except DISCORD_ERRORS + (AttributeError, TypeError) as err:
        _log.info("%s", f"[JACKPOT] Không đăng được tin công khai: {err}")
        return False


__all__ = [
    "BIG_WIN_MIN",
    "MAX_WIN_LINES",
    "announce_big_win",
    "biggest_win",
    "build_big_win_text",
    "is_big_win",
]
