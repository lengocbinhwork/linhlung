"""Bộ định tuyến lệnh dùng chung cho các bảng Persistent View (Giải trí & Tra cứu).

Bảng chỉ là lớp UI: khi người dùng bấm nút / gửi modal, module này tái dùng **đúng
handler lệnh tiền tố cũ** (``handle_economy_command``, ``handle_job_ui_command``,
``handle_lookup_commands``) qua :class:`shared.interaction_shim.PanelMessageShim`,
nên không có logic nghiệp vụ nào bị nhân bản.

Quy ước hiển thị:
    * Kết quả trả **ephemeral** (followup) và **không đè** bảng chính → người dùng
      bấm tiếp được nhiều nút.
    * Ngoại lệ công khai: ``sanxin`` (để người khác bấm nút tặng) — tự xoá sau 15 phút.
"""
from __future__ import annotations

import re
from typing import Any

from community.community_features import handle_economy_command
from core.commands import handle_lookup_commands
from economy.job_ui import handle_job_ui_command
from shared.interaction_shim import PanelMessageShim, defer_ephemeral, reply_ephemeral
from shared.errors import UI_ERRORS
from shared.logger_setup import get_logger

_log = get_logger("hub_commands")

#: Phạm vi lệnh được phép chạy trên từng bảng.
SCOPE_GAME = "game"
SCOPE_LOOKUP = "lookup"
SCOPE_ALL = "all"

_MENTION_RE = re.compile(r"<@!?(\d+)>")


def extract_user_id(raw: Any) -> int:
    """Lấy user id từ ``<@123>``, ``123`` hoặc chuỗi có lẫn số."""
    text = str(raw or "")
    match = _MENTION_RE.search(text)
    if match:
        return int(match.group(1))
    digits = re.sub(r"[^0-9]", "", text)
    return int(digits) if digits else 0


async def resolve_member(interaction: Any, raw: Any) -> Any | None:
    """Tìm ``discord.Member`` theo mention/id để dùng cho lệnh cần ``message.mentions``."""
    uid = extract_user_id(raw)
    if uid <= 0:
        return None
    guild = getattr(interaction, "guild", None)
    if guild is None:
        return None
    getter = getattr(guild, "get_member", None)
    member = getter(uid) if getter else None
    if member is not None:
        return member
    fetcher = getattr(guild, "fetch_member", None)
    if fetcher is None:
        return None
    try:
        return await fetcher(uid)
    except UI_ERRORS as err:  # thành viên đã rời bang / thiếu quyền
        _log.info("%s", f"[HUB] Không tìm thấy thành viên {uid}: {err}")
        return None


async def _run_game_scope(shim: PanelMessageShim, text: str) -> bool:
    """Lệnh kinh tế + việc làm (Giải trí đường)."""
    if await handle_economy_command(shim, text, text.lower()):
        return True
    cmd = text.split()[0].lower() if text.split() else ""
    if cmd and await handle_job_ui_command(shim, cmd):
        return True
    return False


async def _run_lookup_scope(interaction: Any, shim: PanelMessageShim, text: str) -> bool:
    """Lệnh tra cứu (``shoso``, ``skienthuc``, ``svaitro``…)."""
    bot = getattr(interaction, "client", None)
    return bool(await handle_lookup_commands(shim, text, text.lower(), bot, getattr(interaction, "user", None)))


async def run_prefix_command(
    interaction: Any,
    text: str,
    *,
    scope: str = SCOPE_GAME,
    public: bool = False,
    mentions: list[Any] | None = None,
    room_id: int | None = None,
    announce: str = "",
) -> bool:
    """Chạy một lệnh tiền tố trên ngữ cảnh interaction; kết quả trả ephemeral.

    Trả ``True`` nếu có handler nhận lệnh. Không bao giờ raise ra ngoài.
    """
    command = str(text or "").strip()
    if not command:
        return False
    await defer_ephemeral(interaction, thinking=False)
    shim = PanelMessageShim(
        interaction,
        command,
        public=public,
        mentions=mentions,
        room_id=room_id,
        edit_first=False,  # luôn followup: giữ nguyên bảng chính để bấm tiếp
    )
    try:
        if scope == SCOPE_LOOKUP:
            handled = await _run_lookup_scope(interaction, shim, command)
        elif scope == SCOPE_ALL:
            handled = await _run_lookup_scope(interaction, shim, command) or await _run_game_scope(shim, command)
        else:
            handled = await _run_game_scope(shim, command)
    except UI_ERRORS as err:  # ranh giới UI: lỗi nghiệp vụ phải trả lời, không làm sập bảng
        _log.info("%s", f"[HUB] Lỗi khi chạy `{command}`: {err}")
        await reply_ephemeral(interaction, f"⚠️ Lỗi khi chạy `{command}`: {err}")
        return True
    if not handled:
        await reply_ephemeral(interaction, f"⚠️ Lệnh `{command}` chưa được hỗ trợ trên bảng này.")
        return False
    if public:
        await reply_ephemeral(
            interaction,
            announce or "📣 Đã đăng công khai (tin tự xoá sau 15 phút).",
        )
    elif shim.channel.sent_count == 0:
        await reply_ephemeral(interaction, "✅ Đã thực hiện.")
    return True


async def run_public_sanxin(interaction: Any, extra: str = "") -> bool:
    """Ngoại lệ công khai duy nhất của bảng: kêu gọi tặng Ngân phiếu (có nút bấm)."""
    text = "sanxin" + (f" {extra}".strip() if str(extra or "").strip() else "")
    return await run_prefix_command(
        interaction,
        text,
        scope=SCOPE_GAME,
        public=True,
        announce="📣 Đã đăng lời kêu gọi ra kênh chung — mọi người có thể bấm nút tặng Ngân phiếu!",
    )


__all__ = [
    "SCOPE_ALL",
    "SCOPE_GAME",
    "SCOPE_LOOKUP",
    "extract_user_id",
    "resolve_member",
    "run_prefix_command",
    "run_public_sanxin",
]
