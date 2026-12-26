"""Shim tương tác dùng chung cho các bảng **Persistent View** (nút cố định).

Mục đích: mọi bảng điều khiển (admin / giải trí / tra cứu) đều tái dùng đúng
handler lệnh tiền tố cũ mà **không nhân bản logic nghiệp vụ**. Module này cung cấp:

* ``defer_ephemeral`` / ``reply_ephemeral`` / ``edit_ephemeral`` / ``show_ephemeral``
  — trả lời **ẩn (ephemeral)** và sửa đè tin ẩn thay vì đăng thêm tin mới.
* ``PanelMessageShim`` — giả lập ``discord.Message`` để gọi lại handler lệnh
  (``message.author`` / ``message.channel.send`` …), với kênh ảo bên dưới.
* ``EphemeralChannel`` — kênh ảo: ``send`` chuyển thành phản hồi ephemeral của
  interaction; có thể chuyển sang **công khai** (kèm ``delete_after``) cho vài
  ngoại lệ được phép (``sanxin``, thông báo jackpot).

Quy ước:
    * Không import nghiệp vụ (community/economy/core) ở đây để tránh vòng lặp import.
    * Mọi văn bản gửi đi đều được cắt còn :data:`MAX_MESSAGE_CHARS` ký tự.
"""
from __future__ import annotations

from typing import Any

from shared.errors import DISCORD_ERRORS
from shared.logger_setup import get_logger

try:  # pragma: no cover - môi trường tối giản không có discord.py
    import discord
except ImportError:  # pragma: no cover
    discord = None  # type: ignore[assignment]

_log = get_logger("interaction_shim")

#: Giới hạn an toàn dưới 2000 ký tự của Discord.
MAX_MESSAGE_CHARS = 1900
#: Tin công khai (ngoại lệ) tự xoá sau 15 phút để không trôi kênh.
PUBLIC_DELETE_AFTER = 900
#: Câu trả lời mặc định khi handler không gửi gì.
FALLBACK_TEXT = "✅ Đã thực hiện."


# ==============================================================================
# 1. TIỆN ÍCH CƠ BẢN
# ==============================================================================
def clip(text: Any, limit: int = MAX_MESSAGE_CHARS) -> str:
    """Chuẩn hoá nội dung về chuỗi ngắn gọn, an toàn cho Discord."""
    out = str(text if text is not None else "").strip() or FALLBACK_TEXT
    return out[:limit]


def response_done(interaction: Any) -> bool:
    """``True`` nếu interaction đã được phản hồi/defer (không thể ``send_message`` nữa)."""
    response = getattr(interaction, "response", None)
    checker = getattr(response, "is_done", None)
    if checker is None:
        return False
    try:
        return bool(checker())
    except (TypeError, ValueError):  # pragma: no cover - fake interaction lạ
        return False


def message_is_ephemeral(interaction: Any) -> bool:
    """``True`` nếu nút bấm nằm trong tin **ephemeral** (được phép sửa tại chỗ).

    Nút trên bảng Persistent View công khai phải trả lời bằng tin ẩn **mới**;
    nếu gọi ``response.edit_message`` ở đó sẽ ghi đè chính bảng đã ghim.
    """
    message = getattr(interaction, "message", None)
    if message is None:
        return False
    flags = getattr(message, "flags", None)
    return bool(getattr(flags, "ephemeral", False))


def _payload_kwargs(
    *,
    embed: Any = None,
    embeds: Any = None,
    view: Any = None,
    file: Any = None,
    files: Any = None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    if embed is not None:
        kwargs["embed"] = embed
    if embeds is not None:
        kwargs["embeds"] = list(embeds)
    if view is not None:
        kwargs["view"] = view
    if file is not None:
        kwargs["file"] = file
    if files is not None:
        kwargs["files"] = list(files)
    return kwargs


def _has_payload(kwargs: dict[str, Any]) -> bool:
    """Có embed/view/file đi kèm hay không (kể cả danh sách rỗng đã truyền)."""
    return any(key in kwargs for key in ("embed", "embeds", "view", "file", "files"))


def _text_for_payload(content: Any, kwargs: dict[str, Any]) -> str:
    """Chỉ dùng :data:`FALLBACK_TEXT` khi **không có** nội dung lẫn payload nào.

    Trước đây mọi phản hồi kèm embed đều bị chèn thêm ``✅ Đã thực hiện.`` phía trên.
    """
    raw = str(content if content is not None else "").strip()
    if raw:
        return raw[:MAX_MESSAGE_CHARS]
    if _has_payload(kwargs):
        return ""
    return FALLBACK_TEXT


# ==============================================================================
# 2. PHẢN HỒI EPHEMERAL
# ==============================================================================
async def defer_ephemeral(interaction: Any, *, thinking: bool = False) -> bool:
    """Defer ẩn (nếu chưa phản hồi) để có thời gian chạy handler nghiệp vụ."""
    response = getattr(interaction, "response", None)
    if response is None or response_done(interaction):
        return False
    try:
        await response.defer(ephemeral=True, thinking=thinking)
        return True
    except TypeError:  # pragma: no cover - bản discord.py cũ không có thinking=
        await response.defer(ephemeral=True)
        return True
    except DISCORD_ERRORS + (AttributeError,) as err:
        _log.info("%s", f"[SHIM] Không defer được interaction: {err}")
        return False


async def reply_ephemeral(
    interaction: Any,
    content: Any = None,
    *,
    embed: Any = None,
    embeds: Any = None,
    view: Any = None,
    file: Any = None,
    files: Any = None,
) -> bool:
    """Trả lời **ẩn**; tự dùng ``followup`` khi interaction đã defer."""
    response = getattr(interaction, "response", None)
    if response is None:
        return False
    kwargs = _payload_kwargs(embed=embed, embeds=embeds, view=view, file=file, files=files)
    text = _text_for_payload(content, kwargs)
    try:
        if response_done(interaction):
            followup = getattr(interaction, "followup", None)
            if followup is None:
                return False
            await followup.send(text, ephemeral=True, **kwargs)
        else:
            await response.send_message(text, ephemeral=True, **kwargs)
        return True
    except DISCORD_ERRORS + (AttributeError, TypeError) as err:
        _log.info("%s", f"[SHIM] Không trả lời ephemeral được: {err}")
        return False


async def edit_ephemeral(
    interaction: Any,
    content: Any = None,
    *,
    embed: Any = None,
    embeds: Any = None,
    view: Any = None,
    keep_view: bool = False,
    file: Any = None,
    files: Any = None,
) -> bool:
    """Sửa **đúng tin ephemeral** của interaction (không đăng thêm tin mới)."""
    editor = getattr(interaction, "edit_original_response", None)
    if editor is None:
        return False
    kwargs = _payload_kwargs(embed=embed, embeds=embeds, view=view, file=file, files=files)
    text = _text_for_payload(content, kwargs)
    if view is None and not keep_view:
        kwargs["view"] = None
    try:
        await editor(content=text, **kwargs)
        return True
    except DISCORD_ERRORS + (AttributeError, TypeError) as err:
        _log.info("%s", f"[SHIM] Không sửa được tin ephemeral: {err}")
        return False


async def show_ephemeral(
    interaction: Any,
    content: Any = None,
    *,
    embed: Any = None,
    embeds: Any = None,
    view: Any = None,
) -> bool:
    """Hiển thị bảng con/trang mới bằng cách **đè lên tin ẩn đang mở**.

    Thứ tự ưu tiên: ``response.edit_message`` (nút trong tin ẩn) → ``edit_original_response``
    (tin ẩn đã defer) → ``reply_ephemeral`` (fallback). Nút trên bảng công khai luôn
    nhận tin ẩn **mới** — không bao giờ ghi đè bảng đã ghim.
    """
    if response_done(interaction):
        if await edit_ephemeral(interaction, content, embed=embed, embeds=embeds, view=view):
            return True
        return await reply_ephemeral(interaction, content, embed=embed, embeds=embeds, view=view)
    response: Any = getattr(interaction, "response", None)
    kwargs = _payload_kwargs(embed=embed, embeds=embeds, view=view)
    text = _text_for_payload(content, kwargs)
    # Chỉ sửa tại chỗ khi tin hiện tại là ephemeral; bảng công khai thì trả lời tin ẩn mới.
    if not message_is_ephemeral(interaction):
        return await reply_ephemeral(interaction, text, embed=embed, embeds=embeds, view=view)
    try:
        await response.edit_message(content=text, **kwargs)
        return True
    except (AttributeError, TypeError):
        return await reply_ephemeral(interaction, content, embed=embed, embeds=embeds, view=view)
    except DISCORD_ERRORS as err:
        _log.info("%s", f"[SHIM] Không edit_message được, thử edit tin gốc: {err}")
        if await edit_ephemeral(interaction, content, embed=embed, embeds=embeds, view=view):
            return True
        return await reply_ephemeral(interaction, content, embed=embed, embeds=embeds, view=view)


# ==============================================================================
# 3. KÊNH ẢO (EPHEMERAL HOẶC CÔNG KHAI CÓ TỰ XOÁ)
# ==============================================================================
class EphemeralChannel:
    """Kênh ảo gắn với interaction: ``send`` → phản hồi ephemeral của người bấm.

    Tham số:
        public: nếu ``True`` thì gửi **công khai** vào kênh thật (kèm
            ``delete_after=PUBLIC_DELETE_AFTER``) — chỉ dùng cho ngoại lệ được phép.
        room_id: mã phòng riêng (mặc định suy ra từ kênh + người dùng) để các
            phiên minigame của mỗi người không giẫm lên nhau.
    """

    private = True

    def __init__(
        self,
        interaction: Any,
        *,
        public: bool = False,
        room_id: int | None = None,
        edit_first: bool = True,
    ) -> None:
        self.interaction = interaction
        self.public = bool(public)
        self.private = not self.public
        #: ``True``: lần gửi đầu tiên đè lên tin ẩn đang mở (bảng con); ``False``: luôn followup.
        self.edit_first = bool(edit_first)
        self.public_channel = getattr(interaction, "channel", None)
        self.guild = getattr(interaction, "guild", None)
        channel_id = int(getattr(interaction, "channel_id", 0) or 0)
        user = getattr(interaction, "user", None)
        self.user = user
        self.user_id = int(getattr(user, "id", 0) or 0)
        self.parent_id = channel_id
        self.id = int(room_id) if room_id else _make_room_id(channel_id, self.user_id)
        self.name = "private"
        self.mention = ""
        self.sent_count = 0
        self._acked = False

    # -- tiện ích nội bộ ------------------------------------------------------
    def _ack(self) -> bool:
        """Đánh dấu interaction đã được phản hồi (defer ẩn) — đồng bộ, không await."""
        done = response_done(self.interaction)
        if not done:
            # Không thể await ở đây; ``send`` sẽ tự defer trước khi gửi.
            return False
        self._acked = True
        return True

    async def _ensure_ack(self) -> None:
        if response_done(self.interaction):
            self._acked = True
            return
        await defer_ephemeral(self.interaction, thinking=False)
        self._acked = True

    async def send(self, content: Any = None, **kwargs: Any) -> Any:
        """Gửi nội dung; trả về ``discord.Message`` nếu lấy được (để còn ``edit``)."""
        send_kwargs = _payload_kwargs(
            embed=kwargs.get("embed"),
            embeds=kwargs.get("embeds"),
            view=kwargs.get("view"),
            file=kwargs.get("file"),
            files=kwargs.get("files"),
        )
        text = _text_for_payload(content, send_kwargs)
        if self.public:
            return await self._send_public(text, send_kwargs)
        return await self._send_private(text, send_kwargs)

    async def _send_public(self, text: str, send_kwargs: dict[str, Any]) -> Any:
        channel = self.public_channel
        if channel is None or not hasattr(channel, "send"):
            # Không có kênh thật (test/ngoài guild): lùi về ephemeral cho an toàn.
            return await self._send_private(text, send_kwargs)
        try:
            message = await channel.send(text, delete_after=PUBLIC_DELETE_AFTER, **send_kwargs)
            self.sent_count += 1
            return message
        except DISCORD_ERRORS + (AttributeError, TypeError) as err:
            _log.info("%s", f"[SHIM] Không gửi công khai được, lùi về ephemeral: {err}")
            return await self._send_private(text, send_kwargs)

    async def _send_private(self, text: str, send_kwargs: dict[str, Any]) -> Any:
        interaction = self.interaction
        if not response_done(interaction):
            response: Any = getattr(interaction, "response", None)
            try:
                await response.send_message(text, ephemeral=True, **send_kwargs)
                self._acked = True
                self.sent_count += 1
                return await self._original_message()
            except DISCORD_ERRORS + (AttributeError, TypeError) as err:
                _log.info("%s", f"[SHIM] send_message lỗi, thử followup ẩn: {err}")
        if self.sent_count == 0 and self.edit_first and await self._edit_into_original(text, send_kwargs):
            self.sent_count += 1
            return await self._original_message()
        followup = getattr(interaction, "followup", None)
        if followup is None:
            return None
        try:
            message = await followup.send(text, ephemeral=True, wait=True, **send_kwargs)
            self.sent_count += 1
            return message
        except TypeError:  # pragma: no cover - followup giả không nhận wait=
            message = await followup.send(text, ephemeral=True, **send_kwargs)
            self.sent_count += 1
            return message
        except DISCORD_ERRORS + (AttributeError,) as err:
            _log.info("%s", f"[SHIM] Không gửi followup ẩn được: {err}")
            return None

    async def _edit_into_original(self, text: str, send_kwargs: dict[str, Any]) -> bool:
        """Đè lên tin ẩn đang mở (bảng chính) thay vì đăng thêm tin."""
        editor = getattr(self.interaction, "edit_original_response", None)
        if editor is None:
            return False
        try:
            await editor(content=text, **send_kwargs)
            return True
        except DISCORD_ERRORS + (AttributeError, TypeError) as err:
            _log.info("%s", f"[SHIM] Không đè được tin ẩn gốc: {err}")
            return False

    async def _original_message(self) -> Any:
        getter = getattr(self.interaction, "original_response", None)
        if getter is None:
            return None
        try:
            return await getter()
        except DISCORD_ERRORS + (AttributeError, TypeError) as err:
            _log.info("%s", f"[SHIM] Không lấy được tin gốc: {err}")
            return None


def _make_room_id(channel_id: int, user_id: int) -> int:
    """Mã phòng riêng ổn định theo (kênh, người dùng) — không đụng snowflake thật."""
    base = int(channel_id or 0)
    uid = int(user_id or 0)
    if base <= 0 and uid <= 0:
        return 1
    return int(f"{base}{uid:0>20d}") if base > 0 else int(f"9{uid:0>20d}")


# ==============================================================================
# 4. MESSAGE SHIM (TÁI DÙNG HANDLER LỆNH TIỀN TỐ)
# ==============================================================================
class PanelMessageShim:
    """Giả lập ``discord.Message`` để gọi lại handler lệnh tiền tố trên interaction."""

    def __init__(
        self,
        interaction: Any,
        content: str = "",
        *,
        public: bool = False,
        mentions: list[Any] | None = None,
        room_id: int | None = None,
        attachments: list[Any] | None = None,
        edit_first: bool = True,
    ) -> None:
        user = getattr(interaction, "user", None)
        self.author = user
        self.guild = getattr(interaction, "guild", None)
        self.channel = EphemeralChannel(interaction, public=public, room_id=room_id, edit_first=edit_first)
        self.mentions: list[Any] = list(mentions or [])
        self.content = str(content or "")
        self.id = 0
        self.webhook_id = None
        self.type = None
        self.reference = None
        self.attachments: list[Any] = list(attachments or [])
        self.stickers: list[Any] = []
        self.embeds: list[Any] = []
        self.created_at = None
        self.jump_url = ""
        self.user = user
        self.application_id = None

    @property
    def display_name(self) -> str:
        user = self.author
        return str(getattr(user, "display_name", None) or getattr(user, "name", "") or "")

    async def reply(self, content: Any = None, **kwargs: Any) -> Any:
        return await self.channel.send(content, **kwargs)

    async def delete(self) -> None:
        """Tin giả không tồn tại thật → không làm gì (giữ tương thích handler)."""
        return None

    async def edit(self, **kwargs: Any) -> Any:
        return None


__all__ = [
    "FALLBACK_TEXT",
    "MAX_MESSAGE_CHARS",
    "PUBLIC_DELETE_AFTER",
    "EphemeralChannel",
    "PanelMessageShim",
    "clip",
    "defer_ephemeral",
    "edit_ephemeral",
    "message_is_ephemeral",
    "reply_ephemeral",
    "response_done",
    "show_ephemeral",
]
