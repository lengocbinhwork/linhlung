"""Bảng Điều Khiển Admin cố định tại kênh ``#cmd`` (Persistent View — không bị trôi kênh).

Vì sao cần module riêng?
* Tin nhắn bảng điều khiển luôn nằm ở ``ADMIN_CMD_CHANNEL_ID`` và được **ghim (pin)**
  nên không bị đẩy trôi khỏi tầm mắt khi kênh sôi nổi.
* Mọi nút/menu/modal là **Persistent View** (``timeout=None`` + ``custom_id`` cố định)
  và được ``bot.add_view(...)`` đăng ký lại trong ``on_ready`` → bấm vẫn chạy sau restart.
* Đăng/làm mới chỉ **edit** đúng tin cũ (lưu ``channel_id``/``message_id`` vào
  ``data/admin_panel_state.json``) để không spam kênh.
* **Chống trôi**: mọi phản hồi của callback đều ``ephemeral=True``.
* **Bảo mật**: mọi callback (nút/select/modal) đều kiểm tra ``ADMIN_USER_IDS``.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any

from core.admin_ops import (
    adjust_currency,
    currency_choices,
    currency_icon,
    currency_label,
    gift_all,
)
from core.logger_setup import get_logger
from economy.economy_plus import normalize_currency, parse_amount_token
from shared.config import ADMIN_CMD_CHANNEL_ID, ADMIN_USER_IDS, DATA_DIR
from shared.errors import DB_ERRORS, DISCORD_ERRORS, DISCORD_VIEW_ERRORS, JSON_ERRORS
from shared.panel_publisher import deploy_panel

try:
    import discord
except ImportError:  # pragma: no cover - môi trường tối giản không cài discord.py
    discord = None  # type: ignore[assignment]

_log = get_logger("admin_panel")

PANEL_STATE_FILE = os.path.join(DATA_DIR, "admin_panel_state.json")
PANEL_TITLE = "🛡️ BẢNG ĐIỀU KHIỂN ADMIN — LINH LUNG"
PANEL_COLOR = 0x8B5CF6

#: Tiền tố custom_id dùng chung; mọi custom_id con phải CỐ ĐỊNH và DUY NHẤT.
PANEL_ID_PREFIX = "linhlung:adminpanel:"
SEL_CURRENCY_ID = PANEL_ID_PREFIX + "sel:tien"
SEL_GIFT_ID = PANEL_ID_PREFIX + "sel:qua"
SEL_SYSTEM_ID = PANEL_ID_PREFIX + "sel:hethong"
SEL_KNOWLEDGE_ID = PANEL_ID_PREFIX + "sel:trithuc"
BTN_GIFT_CONFIRM_ID = PANEL_ID_PREFIX + "btn:xacnhan"
BTN_GIFT_CANCEL_ID = PANEL_ID_PREFIX + "btn:huy"
MODAL_CURRENCY_ID = PANEL_ID_PREFIX + "mdl:tien"
MODAL_GIFT_ID = PANEL_ID_PREFIX + "mdl:qua"
MODAL_GHIM_ID = PANEL_ID_PREFIX + "mdl:ghim"
MODAL_FORGET_ID = PANEL_ID_PREFIX + "mdl:forget"
MODAL_SETRATE_ID = PANEL_ID_PREFIX + "mdl:setrate"

#: (lệnh, nhãn hiển thị) — nhóm Hệ thống & Đồng bộ.
SYSTEM_ACTIONS: tuple[tuple[str, str], ...] = (
    ("shealth", "🩺 Sức khỏe hệ thống"),
    ("susage", "📊 Thống kê gọi AI (7 ngày)"),
    ("schannels", "📡 Bản đồ cấu hình kênh"),
    ("smediastats", "🖼️ Kho media & tỉ lệ biểu cảm"),
    ("ssynclog", "🧾 Đồng bộ log lên Drive"),
    ("ssynccode", "💻 Đồng bộ mã nguồn lên Drive"),
    ("ssyncknowledge", "🧠 Đồng bộ tri thức lên Drive"),
    ("ssyncevents", "📅 Nạp lại cấu hình & sự kiện"),
)

#: (lệnh, nhãn hiển thị) — nhóm Tri thức & Cấu hình. 3 lệnh đầu mở Modal.
KNOWLEDGE_ACTIONS: tuple[tuple[str, str], ...] = (
    ("sghim", "📌 Ghim tri thức (chủ đề + nội dung)"),
    ("sforget", "🗑️ Xóa tri thức (ID / từ khóa)"),
    ("ssetrate", "⚙️ Chỉnh tỉ lệ chat (reaction/emoji...)"),
    ("sgossip", "🍵 Chuyện hóng gần đây"),
    ("sbxhchat", "🏅 BXH sôi nổi chat"),
    ("stopchat", "🏆 Top chat theo cấp"),
    ("setup_luu_phai", "⚔️ Đăng bảng nút 8 lưu phái"),
    ("sync_baodanh", "📝 Đồng bộ tên ingame từ báo danh"),
    ("ssetuptable", "🧩 Setup bảng nút lưu phái (#cmd)"),
)

#: Modal mở ra thay vì chạy ngay.
MODAL_ACTIONS = frozenset({"sghim", "sforget", "ssetrate"})

#: Lệnh "slash name" → lệnh prefix tương đương để tái dùng handler cũ.
ACTION_ALIASES = {"setup_luu_phai": "ssetuptable", "sync_baodanh": "ssyncbaodanh"}

_USER_ID_RE = re.compile(r"<@!?(\d+)>")
_SNOWFLAKE_RE = re.compile(r"^\d{15,25}$")


# ==============================================================================
# 1. TRẠNG THÁI BẢNG ĐIỀU KHIỂN (channel_id / message_id)
# ==============================================================================
def load_admin_panel_state() -> dict[str, int]:
    """Đọc ``data/admin_panel_state.json``; trả dict rỗng nếu chưa có/hỏng."""
    try:
        with open(PANEL_STATE_FILE, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except JSON_ERRORS as err:
        _log.info("%s", f"[PANEL] Chưa đọc được state ({PANEL_STATE_FILE}): {err}")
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


def save_admin_panel_state(channel_id: Any, message_id: Any) -> bool:
    """Ghi state nguyên tử (tmp + os.replace) để lần khởi động sau edit đúng tin cũ."""
    payload = {
        "channel_id": int(channel_id or 0),
        "message_id": int(message_id or 0),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    tmp_path = PANEL_STATE_FILE + ".tmp"
    try:
        os.makedirs(os.path.dirname(PANEL_STATE_FILE) or ".", exist_ok=True)
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, PANEL_STATE_FILE)
        return True
    except JSON_ERRORS as err:
        _log.info("%s", f"[PANEL] Không ghi được state ({PANEL_STATE_FILE}): {err}")
        return False


# ==============================================================================
# 2. TIỆN ÍCH KIỂM TRA QUYỀN + TRẢ LỜI EPHEMERAL
# ==============================================================================
def is_admin_user(user: Any) -> bool:
    """Chỉ ADMIN_USER_IDS được điều khiển bảng (không dựa vào role Discord)."""
    uid = getattr(user, "id", None)
    if uid is None:
        return False
    try:
        return int(uid) in ADMIN_USER_IDS
    except (TypeError, ValueError):
        return False


def _is_admin(interaction: Any) -> bool:
    return is_admin_user(getattr(interaction, "user", None))


async def _deny(interaction: Any) -> None:
    await _reply(interaction, "⛔ Chỉ quản trị viên (ADMIN_USER_IDS) mới được dùng bảng điều khiển này.")


async def _reply(interaction: Any, text: str) -> None:
    """Trả lời **ephemeral** (dùng followup nếu interaction đã defer)."""
    payload = (str(text or "").strip() or "✅ Đã thực hiện.")[:1900]
    response = getattr(interaction, "response", None)
    if response is None:
        return
    if getattr(response, "is_done", lambda: False)():
        await interaction.followup.send(payload, ephemeral=True)
        return
    await response.send_message(payload, ephemeral=True)


async def _defer(interaction: Any) -> None:
    response = getattr(interaction, "response", None)
    if response is None or getattr(response, "is_done", lambda: False)():
        return
    await response.defer(ephemeral=True, thinking=True)


# ==============================================================================
# 3. PARSE INPUT MODAL
# ==============================================================================
async def _edit_ephemeral(interaction: Any, text: str) -> bool:
    """Sửa đúng tin ephemeral của interaction (không đăng thêm tin mới vào kênh)."""
    payload = (str(text or "").strip() or "✅ Đã thực hiện.")[:1900]
    editor = getattr(interaction, "edit_original_response", None)
    if editor is None:
        return False
    try:
        await editor(content=payload, view=None)
        return True
    except DISCORD_ERRORS + (AttributeError, TypeError) as err:
        _log.info("%s", f"[PANEL] Không sửa được tin ephemeral: {err}")
        return False


def parse_signed_amount(raw: Any) -> int | None:
    """``+500`` / ``-500`` / ``500`` / ``5k`` → số nguyên có dấu (``None`` nếu sai)."""
    tok = str(raw or "").strip().replace(" ", "").replace("_", "")
    if not tok:
        return None
    sign = 1
    if tok[0] in "+-−":
        sign = -1 if tok[0] in "-−" else 1
        tok = tok[1:]
    if not tok:
        return None
    val = parse_amount_token(tok)
    if val is None:
        return None
    return sign * val


def parse_user_token(raw: Any, interaction: Any = None) -> tuple[str, str] | None:
    """Nhận ``@mention`` / ``<@id>`` / ``user_id`` / tên hiển thị → ``(id, tên)``."""
    tok = str(raw or "").strip()
    if not tok:
        return None
    mention = _USER_ID_RE.search(tok)
    if mention:
        uid = mention.group(1)
        return uid, _member_name(interaction, uid)
    if _SNOWFLAKE_RE.match(tok):
        return tok, _member_name(interaction, tok)
    guild = getattr(interaction, "guild", None)
    getter = getattr(guild, "get_member_named", None)
    if getter is not None:
        found = getter(tok)
        if found is not None:
            return str(found.id), str(getattr(found, "display_name", None) or getattr(found, "name", None) or tok)
    return None


def _member_name(interaction: Any, user_id: str) -> str:
    guild = getattr(interaction, "guild", None)
    getter = getattr(guild, "get_member", None)
    if getter is not None:
        try:
            member = getter(int(user_id))
        except (TypeError, ValueError):
            member = None
        if member is not None:
            return str(getattr(member, "display_name", None) or getattr(member, "name", user_id))
    user = getattr(interaction, "user", None)
    if user is not None and str(getattr(user, "id", "")) == user_id:
        return str(getattr(user, "display_name", None) or getattr(user, "name", user_id))
    return user_id


# ==============================================================================
# 4. UI: MODAL + VIEW (chỉ định nghĩa khi có discord.py để module import an toàn)
# ==============================================================================
if discord is not None:  # pragma: no cover - phần UI Discord

    class AdminCurrencyModal(discord.ui.Modal):
        """Cộng/Trừ một loại tiền: user_id/@mention + số lượng (+/-) + lý do."""

        def __init__(self, currency_key: str) -> None:
            self.currency_key = normalize_currency(currency_key) or "nganphieu"
            label = currency_label(self.currency_key)
            # KHÔNG đặt custom_id cố định: discord.py lưu modal trong một map toàn cục theo
            # custom_id, nên hai admin mở modal cùng lúc sẽ đè instance của nhau và
            # submit của người trước chạy trên currency_key của người sau.
            super().__init__(title=f"💰 Cộng/Trừ {label}"[:45])
            self.user_input: Any = discord.ui.TextInput(
                label="Người nhận (user_id hoặc @mention)",
                placeholder="vd: @Tên hoặc ID người dùng",
                required=True,
                max_length=100,
            )
            self.amount_input: Any = discord.ui.TextInput(
                label="Số lượng (+ cộng / - trừ)",
                placeholder="vd: 5000 hoặc -5k",
                required=True,
                max_length=32,
            )
            self.reason_input: Any = discord.ui.TextInput(
                label="Lý do (ghi vào audit log)",
                placeholder="vd: Thưởng sự kiện bang chiến",
                required=False,
                max_length=120,
                style=discord.TextStyle.short,
            )
            self.add_item(self.user_input)
            self.add_item(self.amount_input)
            self.add_item(self.reason_input)

        async def on_submit(self, interaction: Any) -> None:
            if not _is_admin(interaction):
                await _deny(interaction)
                return
            parsed_user = parse_user_token(self.user_input.value, interaction)
            if parsed_user is None:
                await _reply(interaction, "⚠️ Không xác định được người nhận. Nhập `user_id` (dãy số) hoặc `@mention`.")
                return
            delta = parse_signed_amount(self.amount_input.value)
            if delta is None or delta == 0:
                await _reply(interaction, "⚠️ Số lượng phải là số khác 0, ví dụ `5000`, `+5k`, `-250`.")
                return
            target_id, target_name = parsed_user
            await _defer(interaction)
            ok, text = await adjust_currency(
                interaction.user,
                target_id,
                target_name,
                self.currency_key,
                delta,
                str(self.reason_input.value or ""),
                channel_id=getattr(interaction, "channel_id", 0) or 0,
            )
            await _reply(interaction, text)

    class AdminGiftModal(discord.ui.Modal):
        """Tặng quà all: số lượng mỗi ví + lý do (bước 1/2)."""

        def __init__(self, currency_key: str) -> None:
            self.currency_key = normalize_currency(currency_key) or "nganphieu"
            label = currency_label(self.currency_key)
            super().__init__(title=f"🎁 Tặng quà all — {label}"[:45])
            self.amount_input: Any = discord.ui.TextInput(
                label="Số lượng mỗi ví",
                placeholder="vd: 1000",
                required=True,
                max_length=32,
            )
            self.reason_input: Any = discord.ui.TextInput(
                label="Lý do (ghi vào audit log)",
                placeholder="vd: Quà Tết toàn server",
                required=False,
                max_length=120,
                style=discord.TextStyle.short,
            )
            self.add_item(self.amount_input)
            self.add_item(self.reason_input)

        async def on_submit(self, interaction: Any) -> None:
            if not _is_admin(interaction):
                await _deny(interaction)
                return
            amount = parse_signed_amount(self.amount_input.value)
            if amount is None or amount <= 0:
                await _reply(interaction, "⚠️ Số lượng phát phải là số dương, ví dụ `1000`.")
                return
            label = currency_label(self.currency_key)
            icon = currency_icon(self.currency_key)
            reason = str(self.reason_input.value or "").strip()
            preview = (
                f"🎁 **XÁC NHẬN PHÁT QUÀ ALL (1/2)**\n"
                f"• Loại tiền: **{icon} {label}**\n"
                f"• Mỗi ví hợp lệ nhận: **+{amount:,} {label}**\n"
                f"• Lý do: *{reason or 'Tặng quà toàn server'}*\n"
                "Bấm **Xác nhận phát** để phát thật, hoặc **Hủy** để bỏ."
            )
            view = AdminGiftConfirmView(self.currency_key, amount, reason)
            await interaction.response.send_message(preview, view=view, ephemeral=True)

    class AdminGiftConfirmView(discord.ui.View):
        """Bước 2/2: xác nhận mới phát (tránh bấm nhầm phát cả server)."""

        def __init__(self, currency_key: str, amount: int, reason: str) -> None:
            super().__init__(timeout=180)
            self.currency_key = normalize_currency(currency_key) or "nganphieu"
            self.amount = int(amount)
            self.reason = reason
            self._busy = False

        @discord.ui.button(
            label="✅ Xác nhận phát",
            style=discord.ButtonStyle.success,
            custom_id=BTN_GIFT_CONFIRM_ID,
            row=0,
        )
        async def confirm_button(self, interaction: Any, button: Any) -> None:
            if not _is_admin(interaction):
                await _deny(interaction)
                return
            if self._busy:
                # Bấm đúp/retry trên cùng một tin nhắn xác nhận sẽ phát quà 2 lần.
                await _reply(interaction, "⏳ Đang phát quà, vui lòng chờ kết quả ở tin nhắn phía trên.")
                return
            self._busy = True
            for _child in self.children:
                if hasattr(_child, "disabled"):
                    _child.disabled = True
            try:
                await _defer(interaction)
                ok, text = await gift_all(
                    interaction.user,
                    self.currency_key,
                    self.amount,
                    self.reason,
                    channel_id=getattr(interaction, "channel_id", 0) or 0,
                )
            finally:
                self._busy = False
            if not await _edit_ephemeral(interaction, text):
                await _reply(interaction, text)

        @discord.ui.button(
            label="❌ Hủy",
            style=discord.ButtonStyle.danger,
            custom_id=BTN_GIFT_CANCEL_ID,
            row=0,
        )
        async def cancel_button(self, interaction: Any, button: Any) -> None:
            if not _is_admin(interaction):
                await _deny(interaction)
                return
            text = "❌ Đã hủy phát quà all — không có ví nào bị cộng."
            await _defer(interaction)
            if not await _edit_ephemeral(interaction, text):
                await _reply(interaction, text)

    class AdminGhimModal(discord.ui.Modal):
        """Ghim tri thức: chủ đề + nội dung."""

        def __init__(self) -> None:
            super().__init__(title="📌 Ghim tri thức bang hội", custom_id=MODAL_GHIM_ID)
            self.topic_input: Any = discord.ui.TextInput(
                label="Chủ đề", placeholder="vd: Quy ước bang chiến", required=True, max_length=120
            )
            self.body_input: Any = discord.ui.TextInput(
                label="Nội dung",
                placeholder="Nội dung cần ghim (tối đa ~450 ký tự)",
                required=True,
                max_length=450,
                style=discord.TextStyle.paragraph,
            )
            self.add_item(self.topic_input)
            self.add_item(self.body_input)

        async def on_submit(self, interaction: Any) -> None:
            if not _is_admin(interaction):
                await _deny(interaction)
                return
            from core.memory_engine import upsert_knowledge_item

            topic = str(self.topic_input.value or "").strip()
            body = str(self.body_input.value or "").strip()
            if not body:
                await _reply(interaction, "⚠️ Nội dung ghim không được để trống.")
                return
            actor_name = str(getattr(interaction.user, "display_name", None) or getattr(interaction.user, "name", None) or "Admin")
            await _defer(interaction)
            ok = await asyncio.to_thread(
                upsert_knowledge_item, "quy_uoc_bang", topic or "Ghim bang hội", body, actor_name, 1, 10
            )
            if ok:
                await _reply(interaction, f"📌 Đã ghim tri thức **{topic or 'Ghim bang hội'}**: `{body[:150]}`")
            else:
                await _reply(interaction, "⚠️ Nội dung ghim quá ngắn hoặc không hợp lệ.")

    class AdminForgetModal(discord.ui.Modal):
        """Xóa tri thức theo ID hoặc từ khóa."""

        def __init__(self) -> None:
            super().__init__(title="🗑️ Xóa tri thức", custom_id=MODAL_FORGET_ID)
            self.token_input: Any = discord.ui.TextInput(
                label="ID tri thức hoặc từ khóa",
                placeholder="vd: 123 hoặc 'bang chiến'",
                required=True,
                max_length=120,
            )
            self.add_item(self.token_input)

        async def on_submit(self, interaction: Any) -> None:
            if not is_admin_user(interaction.user):
                await _deny(interaction)
                return
            from core.memory_engine import delete_knowledge_by_id, list_knowledge

            token = str(self.token_input.value or "").strip().lstrip("#")
            if not token:
                await _reply(interaction, "⚠️ Nhập ID hoặc từ khóa cần xóa.")
                return
            await _defer(interaction)
            if token.isdigit():
                ok = await asyncio.to_thread(delete_knowledge_by_id, int(token))
                if ok:
                    from services.gdrive_sync import sync_knowledge_to_drive_sync

                    await asyncio.to_thread(sync_knowledge_to_drive_sync)
                    await _reply(interaction, f"🗑️ Đã xóa mục tri thức `#{token}`.")
                else:
                    await _reply(interaction, f"⚠️ Không tìm thấy mục tri thức `#{token}`.")
                return
            items = await asyncio.to_thread(list_knowledge, 200)
            needle = token.lower()
            hits = [
                x
                for x in items
                if needle in str(x.get("subject", "")).lower() or needle in str(x.get("fact", "")).lower()
            ]
            if not hits:
                await _reply(interaction, f"🔍 Không có tri thức nào khớp `{token}`.")
                return
            lines = [
                f"• `#{x.get('id')}` **{str(x.get('subject', '')).strip() or '(không chủ đề)'}**: {str(x.get('fact', ''))[:120]}"
                for x in hits[:10]
            ]
            await _reply(
                interaction,
                f"🔍 Khớp `{token}` — nhập lại **ID** để xóa:\n" + "\n".join(lines),
            )

    class AdminSetRateModal(discord.ui.Modal):
        """Chỉnh tỉ lệ chat (reaction/emoji/sticker/gif/cooldown)."""

        def __init__(self) -> None:
            super().__init__(title="⚙️ Chỉnh tỉ lệ chat", custom_id=MODAL_SETRATE_ID)
            self.kind_input: Any = discord.ui.TextInput(
                label="Loại (reaction/emoji/sticker/gif/cooldown)",
                placeholder="vd: reaction",
                required=True,
                max_length=20,
            )
            self.value_input: Any = discord.ui.TextInput(
                label="Giá trị (0-1, 0%-100%, hoặc số giây)",
                placeholder="vd: 0.35 hoặc 35% hoặc 45",
                required=True,
                max_length=20,
            )
            self.add_item(self.kind_input)
            self.add_item(self.value_input)

        async def on_submit(self, interaction: Any) -> None:
            if not _is_admin(interaction):
                await _deny(interaction)
                return
            kind = str(self.kind_input.value or "").strip()
            value = str(self.value_input.value or "").strip()
            await _defer(interaction)
            ran = await run_admin_command(interaction, "ssetrate", f"{kind} {value}")
            if not ran:
                await _reply(interaction, "⚠️ Không chạy được `ssetrate`, kiểm tra lại loại/giá trị.")

    class AdminCurrencySelect(discord.ui.Select):
        def __init__(self) -> None:
            options = [
                discord.SelectOption(
                    label=str(label)[:100],
                    value=key,
                    description="Cộng/Trừ loại tiền này",
                    emoji=currency_icon(key) or None,
                )
                for key, label in currency_choices()
            ]
            super().__init__(
                placeholder="💰 Cộng/Trừ 5 tiền tệ — chọn loại tiền…",
                min_values=1,
                max_values=1,
                options=options,
                custom_id=SEL_CURRENCY_ID,
                row=0,
            )

        async def callback(self, interaction: Any) -> None:
            if not _is_admin(interaction):
                await _deny(interaction)
                return
            await interaction.response.send_modal(AdminCurrencyModal(self.values[0]))

    class AdminGiftSelect(discord.ui.Select):
        def __init__(self) -> None:
            options = [
                discord.SelectOption(
                    label=str(label)[:100],
                    value=key,
                    description="Tặng miễn phí cho toàn bộ ví",
                    emoji=currency_icon(key) or None,
                )
                for key, label in currency_choices()
            ]
            super().__init__(
                placeholder="🎁 Tặng quà all — chọn loại tiền…",
                min_values=1,
                max_values=1,
                options=options,
                custom_id=SEL_GIFT_ID,
                row=1,
            )

        async def callback(self, interaction: Any) -> None:
            if not _is_admin(interaction):
                await _deny(interaction)
                return
            await interaction.response.send_modal(AdminGiftModal(self.values[0]))

    class AdminSystemSelect(discord.ui.Select):
        def __init__(self) -> None:
            options = [
                discord.SelectOption(
                    label=str(label)[:100],
                    value=cmd,
                    description=f"Lệnh: {cmd}"[:100],
                )
                for cmd, label in SYSTEM_ACTIONS
            ]
            super().__init__(
                placeholder="🩺 Hệ thống & Đồng bộ — chọn lệnh…",
                min_values=1,
                max_values=1,
                options=options,
                custom_id=SEL_SYSTEM_ID,
                row=2,
            )

        async def callback(self, interaction: Any) -> None:
            if not _is_admin(interaction):
                await _deny(interaction)
                return
            await _defer(interaction)
            if not await run_admin_command(interaction, self.values[0]):
                await _reply(interaction, "⚠️ Lệnh không chạy được trên bảng điều khiển.")

    class AdminKnowledgeSelect(discord.ui.Select):
        def __init__(self) -> None:
            options = [
                discord.SelectOption(
                    label=str(label)[:100],
                    value=cmd,
                    description=("Mở modal nhập liệu" if cmd in MODAL_ACTIONS else f"Lệnh: {cmd}")[:100],
                )
                for cmd, label in KNOWLEDGE_ACTIONS
            ]
            super().__init__(
                placeholder="🧠 Tri thức & Cấu hình — chọn lệnh…",
                min_values=1,
                max_values=1,
                options=options,
                custom_id=SEL_KNOWLEDGE_ID,
                row=3,
            )

        async def callback(self, interaction: Any) -> None:
            if not _is_admin(interaction):
                await _deny(interaction)
                return
            action = self.values[0]
            if action == "sghim":
                await interaction.response.send_modal(AdminGhimModal())
                return
            if action == "sforget":
                await interaction.response.send_modal(AdminForgetModal())
                return
            if action == "ssetrate":
                await interaction.response.send_modal(AdminSetRateModal())
                return
            await _defer(interaction)
            target = ACTION_ALIASES.get(action, action)
            if not await run_admin_command(interaction, target):
                await _reply(interaction, "⚠️ Lệnh không chạy được trên bảng điều khiển.")

    class AdminPanelView(discord.ui.View):
        """Persistent View: ``timeout=None`` + toàn bộ item có custom_id cố định."""

        def __init__(self) -> None:
            super().__init__(timeout=None)
            self.add_item(AdminCurrencySelect())
            self.add_item(AdminGiftSelect())
            self.add_item(AdminSystemSelect())
            self.add_item(AdminKnowledgeSelect())

else:  # pragma: no cover - môi trường không có discord.py
    AdminCurrencyModal = None  # type: ignore[assignment,misc]
    AdminGiftModal = None  # type: ignore[assignment,misc]
    AdminGiftConfirmView = None  # type: ignore[assignment,misc]
    AdminGhimModal = None  # type: ignore[assignment,misc]
    AdminForgetModal = None  # type: ignore[assignment,misc]
    AdminSetRateModal = None  # type: ignore[assignment,misc]
    AdminCurrencySelect = None  # type: ignore[assignment,misc]
    AdminGiftSelect = None  # type: ignore[assignment,misc]
    AdminSystemSelect = None  # type: ignore[assignment,misc]
    AdminKnowledgeSelect = None  # type: ignore[assignment,misc]
    AdminPanelView = None  # type: ignore[assignment,misc]


# ==============================================================================
# 5. TÁI DÙNG 100% HANDLER ADMIN CŨ QUA "MESSAGE SHIM"
# ==============================================================================
class _FollowupChannel:
    """Kênh giả: mọi ``send`` chuyển thành ``followup.send(ephemeral=True)``."""

    def __init__(self, interaction: Any) -> None:
        self._interaction = interaction
        self.id = int(getattr(interaction, "channel_id", 0) or 0)

    async def send(self, content: Any = None, **kwargs: Any) -> None:
        text = str(content if content is not None else "").strip() or "✅ Đã thực hiện."
        # Ưu tiên sửa tin "đang suy nghĩ" (ephemeral) để nội dung thay thế đúng chỗ,
        # chỉ fallback sang followup nếu không sửa được.
        if await _edit_ephemeral(self._interaction, text[:1900]):
            return
        await self._interaction.followup.send(text[:1900], ephemeral=True)


class _PanelMessageShim:
    """Giả lập ``discord.Message`` để gọi lại ``handle_admin_commands`` không nhân bản logic."""

    def __init__(self, interaction: Any, content: str) -> None:
        self.author = getattr(interaction, "user", None)
        self.guild = getattr(interaction, "guild", None)
        self.channel = _FollowupChannel(interaction)
        self.mentions: list[Any] = []
        self.content = content
        self.id = 0
        self.webhook_id = None

    async def reply(self, content: Any = None, **kwargs: Any) -> None:
        await self.channel.send(content, **kwargs)


async def run_admin_command(interaction: Any, command: str, extra: str = "") -> bool:
    """Chạy một lệnh admin hiện có trên ngữ cảnh interaction (kết quả trả ephemeral)."""
    from core.commands import handle_admin_commands

    text = (str(command or "").strip() + (" " + str(extra).strip() if str(extra or "").strip() else "")).strip()
    if not text:
        return False
    shim = _PanelMessageShim(interaction, text)
    try:
        handled = bool(
            await handle_admin_commands(shim, text, text.lower(), getattr(interaction, "client", None))
        )
        if not handled:
            # Menu "Đồng bộ báo danh" (ssyncbaodanh) nằm ở nhóm lệnh tra cứu, không phải
            # nhóm admin -> trước đây bấm nút luôn báo "Lệnh không chạy được".
            from core.commands import handle_lookup_commands

            handled = bool(
                await handle_lookup_commands(
                    shim,
                    text,
                    text.lower(),
                    getattr(interaction, "client", None),
                    getattr(interaction, "user", None),
                )
            )
    except DB_ERRORS + DISCORD_ERRORS + (OSError, RuntimeError, KeyError) as err:
        _log.info("%s", f"[PANEL] Lỗi khi chạy `{text}`: {err}")
        await _reply(interaction, f"⚠️ Lỗi khi chạy `{command}`: {err}")
        return True
    return handled


# ==============================================================================
# 6. ĐĂNG / LÀM MỚI / GHIM BẢNG ĐIỀU KHIỂN
# ==============================================================================
def build_panel_embed() -> Any:
    """Embed mô tả toàn bộ lệnh admin có trên bảng."""
    if discord is None:
        return None
    system_txt = " · ".join(f"`{cmd}`" for cmd, _lbl in SYSTEM_ACTIONS)
    knowledge_txt = " · ".join(f"`{cmd}`" for cmd, _lbl in KNOWLEDGE_ACTIONS)
    description = (
        "Bảng điều khiển **cố định** tại kênh này: tin nhắn được **ghim** và mọi phản hồi đều "
        "**ẩn (ephemeral)** nên kênh `#cmd` không bao giờ bị trôi.\n\n"
        "💰 **Cộng/Trừ 5 tiền tệ** — `np` Ngân phiếu · `xu` Xu · `vnk` Văn ngọc khóa · "
        "`vnm` Văn ngọc mây · `vnn` Văn ngọc nạp\n"
        "🎁 **Tặng quà all** — phát miễn phí cho mọi ví hợp lệ (bỏ bot), xác nhận 2 bước\n"
        f"🩺 **Hệ thống & Đồng bộ** — {system_txt}\n"
        f"🧠 **Tri thức & Cấu hình** — {knowledge_txt}\n"
        "⌨️ **Gõ tay** — `sadmintien <+|-> @tên <số> <np|xu|vnk|vnm|vnn> [lý do]` · "
        "`sadminquall <số> <np|xu|vnk|vnm|vnn> [lý do]` · `scongxu` · `struxu` · `sadminxu` · `ssetupadmin`\n\n"
        "🔐 Chỉ `ADMIN_USER_IDS` điều khiển được bảng này."
    )
    embed = discord.Embed(
        title=PANEL_TITLE,
        description=description[:4000],
        color=PANEL_COLOR,
    )
    embed.set_footer(text="Linh Lung Admin Panel · Persistent View · /setup_admin_panel để làm mới")
    return embed


async def _resolve_channel(bot: Any, channel_id: int) -> Any:
    channel = None
    getter = getattr(bot, "get_channel", None)
    if getter is not None:
        channel = getter(channel_id)
    if channel is None:
        fetcher = getattr(bot, "fetch_channel", None)
        if fetcher is None:
            return None
        try:
            channel = await fetcher(channel_id)
        except DISCORD_ERRORS as err:
            _log.info("%s", f"[PANEL] Không lấy được kênh {channel_id}: {err}")
            return None
    return channel


async def _find_existing_panel_message(channel: Any, target_channel_id: int) -> Any:
    state = load_admin_panel_state()
    if not state.get("message_id") or int(state.get("channel_id") or 0) != int(target_channel_id):
        return None
    try:
        return await channel.fetch_message(int(state["message_id"]))
    except DISCORD_ERRORS as err:
        _log.info("%s", f"[PANEL] Tin cũ {state.get('message_id')} không còn: {err}")
        return None


async def publish_admin_panel(bot: Any, channel_id: int | None = None, rebuild: bool = False) -> dict[str, Any]:
    """Đăng (hoặc **edit** tin cũ) + **ghim** bảng điều khiển; lưu state.

    Dùng chung ``shared.panel_publisher.deploy_panel`` để có khoá tuần tự theo
    (label, kênh): trước đây bản sao trong module này không có khoá nên hai lần đăng
    đồng thời (on_ready + /setup_admin_panel, hoặc 2 admin) tạo **2 bảng ghim**, state
    chỉ giữ message_id cuối -> bảng còn lại thành mồ côi, không bao giờ được edit.
    """
    if discord is None or AdminPanelView is None:
        return {"ok": False, "error": "Thiếu thư viện discord.py."}
    if bot is None:
        return {"ok": False, "error": "Bot chưa sẵn sàng."}
    target_channel_id = int(channel_id or ADMIN_CMD_CHANNEL_ID or 0)
    if target_channel_id <= 0:
        return {"ok": False, "error": "ADMIN_CMD_CHANNEL_ID chưa được cấu hình."}

    result = await deploy_panel(
        bot,
        embed=build_panel_embed(),
        view=AdminPanelView(),
        target_channel_id=target_channel_id,
        state_loader=load_admin_panel_state,
        state_saver=save_admin_panel_state,
        rebuild=rebuild,
        pin_reason="Bảng điều khiển admin cố định (#cmd)",
        label="ADMINPANEL",
    )
    if result.get("ok"):
        _log.info(
            "%s",
            f"[PANEL] Bảng điều khiển {result.get('action')} tại kênh {target_channel_id} "
            f"(msg={result.get('message_id')}, pinned={result.get('pinned')}).",
        )
    return result


def register_admin_panel_view(bot: Any) -> bool:
    """Đăng ký Persistent View với bot để nút bấm vẫn sống sau restart."""
    if discord is None or AdminPanelView is None or bot is None:
        return False
    add_view = getattr(bot, "add_view", None)
    if add_view is None:
        return False
    try:
        add_view(AdminPanelView())
        return True
    except DISCORD_VIEW_ERRORS as err:
        _log.info("%s", f"[PANEL] Không đăng ký được Persistent View: {err}")
        return False


async def ensure_admin_panel(bot: Any) -> dict[str, Any]:
    """Đảm bảo bảng tồn tại sau restart: chỉ edit tin cũ + ghim lại (không spam)."""
    try:
        return await publish_admin_panel(bot, rebuild=False)
    except DISCORD_ERRORS as err:
        _log.info("%s", f"[PANEL] Bỏ qua tự đăng bảng điều khiển: {err}")
        return {"ok": False, "error": str(err)}


def panel_status_text(result: dict[str, Any]) -> str:
    """Câu xác nhận thân thiện cho lệnh đăng/làm mới."""
    if not result.get("ok"):
        return f"⚠️ Không cập nhật được Bảng Điều Khiển Admin: {result.get('error', 'lỗi không rõ')}"
    action = {"sent": "đăng mới", "edited": "cập nhật tin cũ"}.get(str(result.get("action")), "cập nhật")
    return (
        f"✅ Đã {action} **Bảng Điều Khiển Admin** tại <#{result.get('channel_id')}> "
        f"(message_id=`{result.get('message_id')}`, ghim={result.get('pinned')})."
    )
