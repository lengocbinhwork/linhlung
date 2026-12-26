"""Đăng / làm mới / ghim bảng Persistent View dùng chung (admin, giải trí, tra cứu).

Một chỗ duy nhất xử lý:
    * đọc/ghi state ``data/<ten>_state.json`` (channel_id, message_id);
    * tìm lại tin cũ để **edit** thay vì spam tin mới;
    * ghim tin và lưu state;
    * đăng ký View với bot (``bot.add_view``) để nút còn sống sau restart.

Module không biết nội dung bảng: nơi gọi truyền ``embed``/``view`` (hoặc factory).
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import weakref
from typing import Any, Callable

from shared.errors import DISCORD_ERRORS, DISCORD_VIEW_ERRORS, JSON_ERRORS
from shared.logger_setup import get_logger

_log = get_logger("panel_publisher")

# Khoá theo (event loop, nhãn, kênh) để 2 lệnh đăng bảng chạy song song không tạo 2 tin trùng.
# WeakKeyDictionary: loop của test (asyncio.run mỗi test) tự giải phóng, không rò rỉ lock.
_DEPLOY_LOCKS: "weakref.WeakKeyDictionary[Any, dict[str, asyncio.Lock]]" = weakref.WeakKeyDictionary()


def _deploy_lock(key: str) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    per_loop = _DEPLOY_LOCKS.get(loop)
    if per_loop is None:
        per_loop = {}
        _DEPLOY_LOCKS[loop] = per_loop
    lock = per_loop.get(key)
    if lock is None:
        lock = asyncio.Lock()
        per_loop[key] = lock
    return lock


# ==============================================================================
# 1. STATE (channel_id / message_id)
# ==============================================================================
def load_panel_state(state_file: str) -> dict[str, int]:
    """Đọc state JSON; trả dict rỗng nếu chưa có/hỏng."""
    try:
        with open(state_file, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except JSON_ERRORS as err:
        _log.info("%s", f"[PANEL] Chưa đọc được state ({state_file}): {err}")
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, int] = {}
    for key in ("channel_id", "message_id"):
        try:
            out[key] = int(raw.get(key) or 0)
        except (TypeError, ValueError):
            out[key] = 0
    return out


def save_panel_state(state_file: str, channel_id: Any, message_id: Any) -> bool:
    """Ghi state nguyên tử (tmp + ``os.replace``) để lần sau edit đúng tin cũ."""
    payload = {
        "channel_id": int(channel_id or 0),
        "message_id": int(message_id or 0),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    tmp_path = state_file + ".tmp"
    try:
        os.makedirs(os.path.dirname(state_file) or ".", exist_ok=True)
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, state_file)
        return True
    except JSON_ERRORS as err:
        _log.info("%s", f"[PANEL] Không ghi được state ({state_file}): {err}")
        return False


# ==============================================================================
# 2. TÌM KÊNH / TIN CŨ
# ==============================================================================
async def resolve_channel(bot: Any, channel_id: int) -> Any:
    """Lấy kênh qua cache, fallback ``fetch_channel``; ``None`` nếu thất bại."""
    channel = None
    getter = getattr(bot, "get_channel", None)
    if getter is not None:
        channel = getter(channel_id)
    if channel is not None:
        return channel
    fetcher = getattr(bot, "fetch_channel", None)
    if fetcher is None:
        return None
    try:
        return await fetcher(channel_id)
    except DISCORD_ERRORS as err:
        _log.info("%s", f"[PANEL] Không lấy được kênh {channel_id}: {err}")
        return None


async def find_existing_panel_message(
    channel: Any,
    target_channel_id: int,
    *,
    state_loader: Callable[[], dict[str, int]] | None = None,
) -> Any:
    """Tìm lại tin bảng cũ trong đúng kênh đích (nếu state còn hợp lệ)."""
    state = (state_loader() if state_loader else {}) or {}
    message_id = int(state.get("message_id") or 0)
    if message_id <= 0 or int(state.get("channel_id") or 0) != int(target_channel_id):
        return None
    try:
        return await channel.fetch_message(message_id)
    except DISCORD_ERRORS as err:
        _log.info("%s", f"[PANEL] Tin cũ {message_id} không còn: {err}")
        return None


# ==============================================================================
# 3. ĐĂNG / LÀM MỚI BẢNG
# ==============================================================================
async def deploy_panel(
    bot: Any,
    *,
    embed: Any,
    view: Any,
    target_channel_id: int,
    state_loader: Callable[[], dict[str, int]] | None = None,
    state_saver: Callable[[Any, Any], bool] | None = None,
    rebuild: bool = False,
    pin_reason: str = "Bảng điều khiển cố định (Persistent View)",
    label: str = "PANEL",
) -> dict[str, Any]:
    """Đăng mới hoặc **edit** tin bảng cũ, ghim lại, lưu state.

    Trả ``{"ok", "action", "channel_id", "message_id", "pinned", "error"?}``.
    """
    if bot is None:
        return {"ok": False, "error": "Bot chưa sẵn sàng."}
    if embed is None or view is None:
        return {"ok": False, "error": "Thiếu thư viện discord.py."}
    channel_id = int(target_channel_id or 0)
    if channel_id <= 0:
        return {"ok": False, "error": f"{label} chưa được cấu hình kênh đích."}
    channel = await resolve_channel(bot, channel_id)
    if channel is None:
        return {"ok": False, "error": f"Không tìm thấy kênh ({channel_id})."}

    message = None
    pinned = False
    # Tuần tự hoá đọc state → đăng/edit → ghim → ghi state: tránh 2 admin bấm cùng lúc
    # tạo 2 bảng trùng trong cùng kênh (mất 1 lần ghim, tin cũ thành mồ côi).
    async with _deploy_lock(f"{label}:{channel_id}"):
        message = (
            None
            if rebuild
            else await find_existing_panel_message(channel, channel_id, state_loader=state_loader)
        )
        action = "sent"
        if message is not None:
            try:
                await message.edit(embed=embed, view=view)
                action = "edited"
            except DISCORD_ERRORS as err:
                _log.info("%s", f"[{label}] Không edit được tin cũ, sẽ đăng mới: {err}")
                message = None
        if message is None:
            try:
                message = await channel.send(embed=embed, view=view)
                action = "sent"
            except DISCORD_ERRORS as err:
                return {"ok": False, "error": f"Không đăng được bảng điều khiển: {err}"}

        try:
            await message.pin(reason=pin_reason)
            pinned = True
        except DISCORD_ERRORS as err:
            _log.info("%s", f"[{label}] Không ghim được tin (đã ghim hoặc thiếu quyền): {err}")
        if state_saver is not None:
            state_saver(channel_id, getattr(message, "id", 0))
    _log.info(
        "%s",
        f"[{label}] Bảng {action} tại kênh {channel_id} "
        f"(msg={getattr(message, 'id', 0)}, pinned={pinned}).",
    )
    return {
        "ok": True,
        "action": action,
        "channel_id": channel_id,
        "message_id": int(getattr(message, "id", 0) or 0),
        "pinned": pinned,
    }


def register_persistent_view(bot: Any, view: Any, *, label: str = "PANEL") -> bool:
    """Đăng ký một View cố định với bot (gọi lại mỗi lần ``on_ready``)."""
    if bot is None or view is None:
        return False
    add_view = getattr(bot, "add_view", None)
    if add_view is None:
        return False
    try:
        add_view(view)
        return True
    except DISCORD_VIEW_ERRORS as err:
        _log.info("%s", f"[{label}] Không đăng ký được Persistent View: {err}")
        return False


def panel_status_text(result: dict[str, Any], *, panel_name: str) -> str:
    """Câu xác nhận thân thiện cho lệnh đăng/làm mới bảng."""
    if not result.get("ok"):
        return f"⚠️ Không cập nhật được {panel_name}: {result.get('error', 'lỗi không rõ')}"
    action = {"sent": "đăng mới", "edited": "cập nhật tin cũ"}.get(str(result.get("action")), "cập nhật")
    return (
        f"✅ Đã {action} **{panel_name}** tại <#{result.get('channel_id')}> "
        f"(message_id=`{result.get('message_id')}`, ghim={result.get('pinned')})."
    )


__all__ = [
    "deploy_panel",
    "find_existing_panel_message",
    "load_panel_state",
    "panel_status_text",
    "register_persistent_view",
    "resolve_channel",
    "save_panel_state",
]
