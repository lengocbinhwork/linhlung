"""Bảng **Tra Cứu** — Persistent View cố định (ghim) cho kênh tra cứu.

Cùng khuôn với ``core/admin_panel.py`` và ``core/game_hub_panel.py``:

* ``LookupHubView`` là **View cố định** (``timeout=None``, custom_id
  ``linhlung:lookuphub:<nhom>:<hanhdong>``) được ``bot.add_view`` lại sau restart.
* Chọn nhóm/bản đồ/phân trang đều **edit đè lên tin ẩn** đang mở
  (``interaction.response.edit_message``) — không đăng thêm tin, không trôi kênh.
* Không giới hạn ``ADMIN_USER_IDS`` cho người tra cứu; không có nút quản trị nào.
* Toàn bộ dữ liệu lấy từ :mod:`core.lookup_service` (dùng chung với slash command:
  ``/kyngo``, ``/nhangian``, ``/su_kien``, ``/hoi_ai``, ``/chungkhoan``, ``/vieclam``…).

Kênh đích: ``LOOKUP_CHANNEL_ID`` nếu đã cấu hình (> 0), ngược lại là kênh nơi
quản trị gõ ``/setup_lookup_panel``.
"""
from __future__ import annotations

import asyncio
import math
import os
from dataclasses import dataclass
from typing import Any, Sequence

from core.config import get_characters_config
from core.hub_commands import SCOPE_LOOKUP, run_prefix_command
from core.lookup_service import (
    LOOKUP_CATEGORIES,
    answer_ai_question,
    build_activity_leaderboard_embed,
    build_economy_leaderboard_embed,
    build_events_embed,
    build_help_embed,
    build_job_listing_embed,
    build_keyword_result_embed,
    build_map_detail_text,
    get_category,
    list_map_names,
)
from shared.config import DATA_DIR, LOOKUP_CHANNEL_ID
from shared.errors import DISCORD_ERRORS, DISCORD_VIEW_ERRORS, UI_ERRORS
from shared.interaction_shim import defer_ephemeral, reply_ephemeral, show_ephemeral
from shared.logger_setup import get_logger
from shared.panel_publisher import (
    deploy_panel,
    load_panel_state,
    panel_status_text,
    register_persistent_view,
    save_panel_state,
)

try:  # pragma: no cover - môi trường tối giản không có discord.py
    import discord
except ImportError:  # pragma: no cover
    discord = None  # type: ignore[assignment]

_log = get_logger("lookup_hub_panel")

#: Tiền tố custom_id (không dùng dấu ``_`` cho khóa mới).
LOOKUPHUB_ID_PREFIX = "linhlung:lookuphub:"
LOOKUPHUB_TITLE = "🔎 BẢNG TRA CỨU LINH LUNG"
LOOKUPHUB_STATE_FILE = os.path.join(DATA_DIR, "lookuphub_state.json")
#: Thời gian sống của bảng con (tin ephemeral ~15 phút).
SUBVIEW_TIMEOUT = 900.0
#: Số bản đồ tối đa trên một trang lưới nút.
MAP_PAGE_SIZE = 20
#: Nhóm đã có nút riêng ở bảng chính (không lặp lại ở lưới "Tri Thức").
MAIN_CATEGORY_KEYS = ("ky_ngo", "nhan_gian")
#: Nhóm thư mục JSON hiện ở lưới "Tri Thức" + kho tri thức.
CATEGORY_GRID_KEYS = tuple(c.key for c in LOOKUP_CATEGORIES if c.key not in MAIN_CATEGORY_KEYS)


# ==============================================================================
# 1. KHAI BÁO NÚT
# ==============================================================================
@dataclass(frozen=True)
class LookupButtonSpec:
    """Mô tả một nút của bảng Tra Cứu."""

    key: str
    label: str
    emoji: str
    style: str
    action: str
    command: str = ""
    row: int = 0
    category: str = ""
    map_name: str = ""
    page: int = 0


MAIN_BUTTONS: tuple[LookupButtonSpec, ...] = (
    LookupButtonSpec("kyngo", "Kỳ Ngộ", "🧭", "primary", "grid", row=0, category="ky_ngo"),
    LookupButtonSpec("nhangian", "Nhân Gian", "🏯", "primary", "grid", row=0, category="nhan_gian"),
    LookupButtonSpec("thanhtich", "Thành Tích", "🏅", "secondary", "topic", row=0, category="thanh_tuu"),
    LookupButtonSpec("trithuc", "Tri Thức", "📚", "secondary", "cats", row=0),
    LookupButtonSpec("vaitro", "Vai Trò", "🪪", "primary", "cmd", "svaitro", row=1),
    LookupButtonSpec("hoso", "Hồ Sơ", "📇", "primary", "cmd", "shoso", row=1),
    LookupButtonSpec("sukien", "Sự Kiện", "📅", "success", "event", row=1),
    LookupButtonSpec("hoiai", "Hỏi AI", "🤖", "danger", "modal:ai", row=1),
    LookupButtonSpec("bxhchat", "BXH Chat", "💬", "secondary", "bxh:chat", row=2),
    LookupButtonSpec("bxhxu", "BXH Xu", "💰", "secondary", "bxh:xu", row=2),
    LookupButtonSpec("cophieu", "Cổ Phiếu", "📈", "success", "modal:stock", row=2),
    LookupButtonSpec("vieclam", "Việc Làm", "💼", "success", "jobs", row=2),
    LookupButtonSpec("timkhoa", "Tìm Từ Khóa", "🔎", "primary", "modal:keyword", row=3),
    LookupButtonSpec("trogiup", "Trợ Giúp", "📖", "secondary", "help", row=3),
)

CATEGORY_BUTTONS: tuple[LookupButtonSpec, ...] = tuple(
    LookupButtonSpec(
        key=cat.key,
        label=cat.label,
        emoji=cat.emoji,
        style="secondary",
        action="topic" if cat.topic else "grid",
        row=idx // 4,
        category=cat.key,
    )
    for idx, cat in enumerate(LOOKUP_CATEGORIES)
    if cat.key in CATEGORY_GRID_KEYS
) + (
    LookupButtonSpec("kienthuc", "Kho Tri Thức", "🧠", "primary", "cmd", "skienthuc", row=1),
    LookupButtonSpec("quaylai", "Quay lại", "⬅️", "secondary", "back", row=2),
)

BUTTONS_BY_KIND: dict[str, tuple[LookupButtonSpec, ...]] = {
    "main": MAIN_BUTTONS,
    "cats": CATEGORY_BUTTONS,
}

#: Lệnh quản trị bị cấm tuyệt đối trên bảng tra cứu.
ADMIN_COMMAND_PREFIXES: tuple[str, ...] = (
    "sadmin",
    "sghim",
    "sforget",
    "ssetrate",
    "ssyncbaodanh",
    "scongxu",
    "struxu",
    "ssetup",
)


# ==============================================================================
# 2. LƯỚI BẢN ĐỒ (phân trang khi > MAP_PAGE_SIZE)
# ==============================================================================
def short_label(text: str, limit: int = 60) -> str:
    """Nhãn nút gọn: bỏ xuống dòng, cắt bớt và thêm dấu ba chấm."""
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean or "?"
    return clean[: max(1, limit - 1)].rstrip() + "…"


def map_page_count(names: Sequence[str]) -> int:
    """Số trang lưới nút cho danh sách bản đồ (tối thiểu 1)."""
    return max(1, math.ceil(len(names) / MAP_PAGE_SIZE))


def clamp_page(page: Any, names: Sequence[str]) -> int:
    try:
        value = int(page or 0)
    except (TypeError, ValueError):
        value = 0
    return max(0, min(value, map_page_count(names) - 1))


def build_map_grid_buttons(
    category_key: str,
    page: int = 0,
    names: Sequence[str] | None = None,
) -> tuple[LookupButtonSpec, ...]:
    """Sinh nút cho lưới bản đồ: tối đa 20 mục + hàng điều hướng."""
    names = list(names if names is not None else list_map_names(category_key))
    category = get_category(category_key)
    emoji = category.emoji if category else "🧭"
    page = clamp_page(page, names)
    start = page * MAP_PAGE_SIZE
    chunk = names[start : start + MAP_PAGE_SIZE]

    specs: list[LookupButtonSpec] = []
    for idx, name in enumerate(chunk):
        specs.append(
            LookupButtonSpec(
                key=f"m{start + idx}",
                label=short_label(name),
                emoji=emoji,
                style="secondary" if idx % 2 else "primary",
                action="map",
                row=idx // 5,
                category=category_key,
                map_name=name,
                page=page,
            )
        )
    nav_row = min(4, (len(chunk) + 4) // 5)
    total_pages = map_page_count(names)
    if total_pages > 1:
        if page > 0:
            specs.append(
                LookupButtonSpec("navtruoc", "Trang trước", "⬅️", "secondary", "page", row=nav_row, category=category_key, page=page - 1)
            )
        if page < total_pages - 1:
            specs.append(
                LookupButtonSpec("navsau", "Trang sau", "➡️", "primary", "page", row=nav_row, category=category_key, page=page + 1)
            )
    specs.append(LookupButtonSpec("quaylai", "Quay lại", "⬅️", "secondary", "back", row=nav_row, category=category_key, page=page))
    return tuple(specs)


def build_main_embed() -> Any:
    """Embed bảng chính."""
    if discord is None:  # pragma: no cover
        return None
    desc = (
        "Bảng **cố định** tại kênh này: tin được **ghim**, mọi kết quả trả **ẩn (ephemeral)** "
        "và hiển thị ngay tại chỗ — không trôi kênh.\n\n"
        "🧭 **Kỳ Ngộ** · 🏯 **Nhân Gian** · 🏅 **Thành Tích** · 📚 **Tri Thức** — tra cứu bản đồ\n"
        "🪪 **Vai Trò** · 📇 **Hồ Sơ** · 📅 **Sự Kiện** · 🤖 **Hỏi AI**\n"
        "💬 **BXH Chat** · 💰 **BXH Xu** · 📈 **Cổ Phiếu** · 💼 **Việc Làm**\n\n"
        "Dữ liệu dùng chung với `/kyngo`, `/nhangian`, `/su_kien`, `/hoi_ai`, `/chungkhoan`, "
        "`/vieclam`, `/tim_thu` nên luôn khớp với lệnh slash."
    )
    embed = discord.Embed(title=LOOKUPHUB_TITLE, description=desc[:4000], color=0x1D4ED8)
    embed.set_footer(text="Linh Lung Lookup Hub · Persistent View · /setup_lookup_panel để làm mới")
    return embed


def build_categories_embed() -> Any:
    """Embed lưới "Tri Thức"."""
    if discord is None:  # pragma: no cover
        return None
    lines = [
        f"{c.emoji} **{c.label}** — " + (f"`data/{c.folder}/`" if c.folder else f"tra kho tri thức theo chủ đề `{c.topic}`")
        for c in LOOKUP_CATEGORIES
        if c.key in CATEGORY_GRID_KEYS
    ]
    lines.append("🧠 **Kho Tri Thức** — 5 tri thức nổi bật + tổng số mục đã học")
    embed = discord.Embed(
        title=f"{LOOKUPHUB_TITLE} · TRI THỨC",
        description="\n".join(lines) + "\n\nChọn nhóm bên dưới để xem danh sách bản đồ.",
        color=0x7C3AED,
    )
    return embed


def build_map_grid_embed(category_key: str, page: int = 0, names: Sequence[str] | None = None) -> Any:
    """Embed lưới bản đồ (kèm danh sách chữ để người dùng đọc nhanh)."""
    if discord is None:  # pragma: no cover
        return None
    category = get_category(category_key)
    names = list(names if names is not None else list_map_names(category_key))
    label = category.label if category else category_key
    emoji = category.emoji if category else "🧭"
    if not names:
        return discord.Embed(
            title=f"{emoji} {label.upper()}",
            description=f"Chưa có dữ liệu trong `data/{category.folder if category else category_key}/`.",
            color=0xDC2626,
        )
    page = clamp_page(page, names)
    total_pages = map_page_count(names)
    start = page * MAP_PAGE_SIZE
    chunk = names[start : start + MAP_PAGE_SIZE]
    body = "\n".join(f"• {name}" for name in chunk)
    embed = discord.Embed(
        title=f"{emoji} {label.upper()} — {len(names)} mục",
        description=body[:3800],
        color=category.color if category else 0x1D4ED8,
    )
    if total_pages > 1:
        embed.set_footer(text=f"Trang {page + 1}/{total_pages} · bấm nút để xem chi tiết")
    else:
        embed.set_footer(text="Bấm nút bên dưới để xem chi tiết")
    return embed


# ==============================================================================
# 3. VIEW + MODAL
# ==============================================================================
if discord is not None:
    from core.game_hub_panel import StockModal  # dùng chung modal cổ phiếu

    _STYLES = {
        "primary": discord.ButtonStyle.primary,
        "secondary": discord.ButtonStyle.secondary,
        "success": discord.ButtonStyle.success,
        "danger": discord.ButtonStyle.danger,
    }

    class LookupButton(discord.ui.Button):
        """Nút mang ``action``/``category``/``map_name`` để View tự định tuyến."""

        def __init__(self, spec: LookupButtonSpec, kind: str) -> None:
            custom_id = (
                f"{LOOKUPHUB_ID_PREFIX}maps:{spec.category}:{spec.key}"
                if kind == "maps"
                else f"{LOOKUPHUB_ID_PREFIX}{kind}:{spec.key}"
            )
            super().__init__(
                label=spec.label,
                emoji=spec.emoji,
                style=_STYLES.get(spec.style, discord.ButtonStyle.secondary),
                row=spec.row,
                custom_id=custom_id,
            )
            self.spec = spec
            self.action = spec.action
            self.command = spec.command
            self.category = spec.category
            self.map_name = spec.map_name
            self.page = spec.page

        async def callback(self, interaction: Any) -> None:
            view = self.view
            if view is None:  # pragma: no cover
                return
            await view.handle_action(interaction, self)

    class AIQuestionModal(discord.ui.Modal):
        """Hỏi AI: chọn nhân vật + câu hỏi (Select nằm trong Modal vẫn hợp lệ ở discord.py 2.7)."""

        def __init__(self) -> None:
            super().__init__(title="Hỏi AI Linh Lung", timeout=300)
            options: list[Any] = []
            try:
                chars = (get_characters_config() or {}).get("characters") or {}
                for key, info in list(chars.items())[:25]:
                    name = str((info or {}).get("name") or key)[:90]
                    options.append(discord.SelectOption(label=name[:100], value=str(key)[:100]))
            except UI_ERRORS as err:  # cấu hình nhân vật lạ: vẫn cho hỏi với nhân vật mặc định
                _log.info("%s", f"[LOOKUPHUB] Không đọc được danh sách nhân vật: {err}")
            self.char_select: Any = None
            self.char_input: Any = None
            self._char_map: dict[str, str] = {str(o.value).lower(): str(o.value) for o in options}
            for o in options:
                self._char_map[str(o.label).lower()] = str(o.value)
            if options:
                hint = " / ".join(str(o.label) for o in options[:4])
                self.char_input = discord.ui.TextInput(
                    label="Nhân vật trả lời (tùy chọn)",
                    placeholder=f"Trống = mặc định ({hint})"[:100],
                    max_length=50,
                    required=False,
                )
                self.add_item(self.char_input)
            self.question_input: Any = discord.ui.TextInput(
                label="Câu hỏi của bạn",
                placeholder="Ví dụ: Kỳ ngộ nào ở Bạch Đế Thành?",
                style=discord.TextStyle.paragraph,
                max_length=500,
                required=True,
            )
            self.add_item(self.question_input)

        async def on_submit(self, interaction: Any) -> None:
            question = str(self.question_input.value or "").strip()
            if not question:
                await reply_ephemeral(interaction, "⚠️ Câu hỏi đang trống.")
                return
            char_key = ""
            if getattr(self, "char_input", None) is not None:
                raw = str(self.char_input.value or "").strip().lower()
                if raw:
                    char_key = self._char_map.get(raw, raw)
            sender = getattr(interaction.user, "display_name", None) or getattr(interaction.user, "name", "?")
            await defer_ephemeral(interaction, thinking=True)
            cname, answer = await asyncio.to_thread(answer_ai_question, question, char_key, sender)
            await reply_ephemeral(interaction, f"🤖 **{cname}** trả lời:\n{answer}")

    class KeywordModal(discord.ui.Modal):
        """Tìm từ khóa toàn kho tri thức."""

        def __init__(self) -> None:
            super().__init__(title="Tìm từ khóa", timeout=180)
            self.keyword_input: Any = discord.ui.TextInput(
                label="Từ khóa",
                placeholder="Ví dụ: Bạch Đế Thành, linh căn, bang chiến…",
                max_length=100,
                required=True,
            )
            self.add_item(self.keyword_input)

        async def on_submit(self, interaction: Any) -> None:
            keyword = str(self.keyword_input.value or "").strip()
            if not keyword:
                await reply_ephemeral(interaction, "⚠️ Chưa nhập từ khóa.")
                return
            await defer_ephemeral(interaction)
            embed, view = build_keyword_result_embed(
                keyword, owner_id=int(getattr(interaction.user, "id", 0) or 0)
            )
            await reply_ephemeral(interaction, embed=embed, view=view)

    class LookupHubView(discord.ui.View):
        """Bảng chính ``timeout=None`` (Persistent) hoặc bảng con ephemeral."""

        def __init__(self, kind: str = "main", category: str = "", page: int = 0) -> None:
            self.kind = kind if kind in ("main", "cats", "maps") else "main"
            self.category = category
            self.page = int(page or 0)
            super().__init__(timeout=None if self.kind == "main" else SUBVIEW_TIMEOUT)
            if self.kind == "main":
                specs: tuple[LookupButtonSpec, ...] = MAIN_BUTTONS
            elif self.kind == "cats":
                specs = CATEGORY_BUTTONS
            else:
                specs = build_map_grid_buttons(self.category, self.page)
            for spec in specs:
                self.add_item(LookupButton(spec, self.kind))

        # -- điều hướng ------------------------------------------------------
        async def _show(self, interaction: Any, kind: str, category: str = "", page: int = 0) -> None:
            if kind == "main":
                embed, view = build_main_embed(), LookupHubView("main")
            elif kind == "cats":
                embed, view = build_categories_embed(), LookupHubView("cats")
            else:
                names = await asyncio.to_thread(list_map_names, category)
                page = clamp_page(page, names)
                embed = build_map_grid_embed(category, page, names)
                view = LookupHubView("maps", category, page)
            await show_ephemeral(interaction, embed=embed, view=view)

        # -- hành động -------------------------------------------------------
        async def handle_action(self, interaction: Any, item: Any) -> None:
            action = str(getattr(item, "action", "") or "")
            try:
                if action == "back":
                    in_grid = self.kind == "maps" and self.category in CATEGORY_GRID_KEYS
                    await self._show(interaction, "cats" if in_grid else "main")
                    return
                if action == "cats":
                    await self._show(interaction, "cats")
                    return
                if action == "grid":
                    await self._show(interaction, "maps", str(getattr(item, "category", "")), 0)
                    return
                if action == "page":
                    await self._show(interaction, "maps", str(getattr(item, "category", "")), int(getattr(item, "page", 0)))
                    return
                if action == "topic":
                    await self._show_topic(interaction, str(getattr(item, "category", "")))
                    return
                if action == "map":
                    await self._show_map(interaction, str(getattr(item, "category", "")), str(getattr(item, "map_name", "")))
                    return
                if action in ("modal:ai", "modal:keyword", "modal:stock"):
                    modal_cls = {"modal:ai": AIQuestionModal, "modal:keyword": KeywordModal, "modal:stock": StockModal}[action]
                    await interaction.response.send_modal(modal_cls())
                    return
                if action == "event":
                    await self._send_embed(interaction, await asyncio.to_thread(build_events_embed))
                    return
                if action.startswith("bxh:"):
                    which = action.split(":", 1)[1]
                    builder = build_activity_leaderboard_embed if which == "chat" else build_economy_leaderboard_embed
                    await self._send_embed(interaction, await asyncio.to_thread(builder))
                    return
                if action == "jobs":
                    embed = await asyncio.to_thread(build_job_listing_embed)
                    if embed is None:
                        await reply_ephemeral(interaction, "📭 Hiện chưa có dữ liệu cho mục này.")
                        return
                    from economy.job_ui import JobHubView
                    view = JobHubView(getattr(interaction.user, "id", 0)) if JobHubView is not None else None
                    await reply_ephemeral(interaction, embed=embed, view=view)
                    return
                if action == "help":
                    await self._send_embed(interaction, build_help_embed())
                    return
                if action == "cmd":
                    await run_prefix_command(interaction, str(getattr(item, "command", "")), scope=SCOPE_LOOKUP)
                    return
                await reply_ephemeral(interaction, "⚠️ Nút này chưa được nối hành động.")
            except UI_ERRORS as err:  # ranh giới UI: luôn phản hồi
                _log.info("%s", f"[LOOKUPHUB] Lỗi nút {action}: {err}")
                await reply_ephemeral(interaction, f"⚠️ Có lỗi khi xử lý nút này: {err}")

        async def _send_embed(self, interaction: Any, embed: Any) -> None:
            if embed is None:
                await reply_ephemeral(interaction, "📭 Hiện chưa có dữ liệu cho mục này.")
                return
            await reply_ephemeral(interaction, embed=embed)

        async def _show_topic(self, interaction: Any, category_key: str) -> None:
            category = get_category(category_key)
            if category is None:
                await reply_ephemeral(interaction, "⚠️ Nhóm tra cứu không hợp lệ.")
                return
            await defer_ephemeral(interaction)
            embed, view = build_keyword_result_embed(
                category.topic or category.label,
                owner_id=int(getattr(interaction.user, "id", 0) or 0),
            )
            await reply_ephemeral(interaction, embed=embed, view=view)

        async def _show_map(self, interaction: Any, category_key: str, map_name: str) -> None:
            if not map_name:
                await reply_ephemeral(interaction, "⚠️ Chưa chọn bản đồ.")
                return
            await defer_ephemeral(interaction)
            from core.lookup_service import build_fts_embed, search_category_fts
            owner_id = int(getattr(interaction.user, "id", 0) or 0)
            hits = await asyncio.to_thread(search_category_fts, category_key, map_name, limit=100)
            if hits:
                embed, view = build_fts_embed(category_key, map_name, owner_id=owner_id)
                if embed is not None:
                    await reply_ephemeral(interaction, embed=embed, view=view)
                    return
            text = await asyncio.to_thread(build_map_detail_text, category_key, map_name)
            category = get_category(category_key)
            embed = discord.Embed(
                title=f"{category.emoji if category else '🧭'} {map_name}"[:250],
                description=text[:4000],
                color=category.color if category else 0x1D4ED8,
            )
            await reply_ephemeral(interaction, embed=embed)

else:  # pragma: no cover - môi trường không có discord.py
    LookupButton = None  # type: ignore[assignment,misc]
    LookupHubView = None  # type: ignore[assignment,misc]
    AIQuestionModal = None  # type: ignore[assignment,misc]
    KeywordModal = None  # type: ignore[assignment,misc]


# ==============================================================================
# 4. ĐĂNG / LÀM MỚI / ĐĂNG KÝ PERSISTENT VIEW
# ==============================================================================
def load_lookup_hub_state() -> dict[str, int]:
    """Đọc ``data/lookuphub_state.json``."""
    return load_panel_state(LOOKUPHUB_STATE_FILE)


def save_lookup_hub_state(channel_id: Any, message_id: Any) -> bool:
    """Ghi ``data/lookuphub_state.json`` (nguyên tử)."""
    return save_panel_state(LOOKUPHUB_STATE_FILE, channel_id, message_id)


def register_lookup_hub_view(bot: Any) -> bool:
    """Đăng ký Persistent View với bot (gọi trong ``on_ready``)."""
    if discord is None or LookupHubView is None:
        return False
    return register_persistent_view(bot, LookupHubView("main"), label="LOOKUPHUB")


async def publish_lookup_panel(
    bot: Any,
    channel_id: int | None = None,
    rebuild: bool = False,
    *,
    fallback_channel_id: int = 0,
) -> dict[str, Any]:
    """Đăng (hoặc edit) + ghim bảng Tra Cứu.

    Thứ tự kênh đích: ``channel_id`` → ``LOOKUP_CHANNEL_ID`` (> 0) → kênh hiện tại
    (``fallback_channel_id`` do lệnh ``/setup_lookup_panel`` truyền vào).
    """
    if discord is None or LookupHubView is None:
        return {"ok": False, "error": "Thiếu thư viện discord.py."}
    target = int(channel_id or 0)
    if target <= 0:
        target = int(LOOKUP_CHANNEL_ID or 0)
    if target <= 0:
        target = int(fallback_channel_id or 0)
    if target <= 0:
        return {"ok": False, "error": "Chưa có kênh Tra Cứu (đặt LOOKUP_CHANNEL_ID hoặc gọi lệnh trong kênh mong muốn)."}
    return await deploy_panel(
        bot,
        embed=build_main_embed(),
        view=LookupHubView("main"),
        target_channel_id=target,
        state_loader=load_lookup_hub_state,
        state_saver=save_lookup_hub_state,
        rebuild=rebuild,
        pin_reason="Bảng Tra Cứu cố định (Persistent View)",
        label="LOOKUPHUB",
    )


async def ensure_lookup_hub_panel(bot: Any) -> dict[str, Any]:
    """Sau restart: edit tin cũ + ghim lại. Chỉ tự chạy khi đã cấu hình kênh."""
    if int(LOOKUP_CHANNEL_ID or 0) <= 0:
        return {"ok": False, "skipped": True, "error": "LOOKUP_CHANNEL_ID chưa cấu hình (bỏ qua tự đăng)."}
    try:
        return await publish_lookup_panel(bot, rebuild=False)
    except DISCORD_ERRORS + DISCORD_VIEW_ERRORS as err:
        _log.info("%s", f"[LOOKUPHUB] Bỏ qua tự đăng bảng: {err}")
        return {"ok": False, "error": str(err)}


def lookup_panel_status_text(result: dict[str, Any]) -> str:
    """Câu xác nhận cho ``/setup_lookup_panel``."""
    return panel_status_text(result, panel_name="Bảng Tra Cứu")


__all__ = [
    "ADMIN_COMMAND_PREFIXES",
    "AIQuestionModal",
    "BUTTONS_BY_KIND",
    "CATEGORY_BUTTONS",
    "CATEGORY_GRID_KEYS",
    "KeywordModal",
    "LOOKUPHUB_ID_PREFIX",
    "LOOKUPHUB_STATE_FILE",
    "LOOKUPHUB_TITLE",
    "LookupButtonSpec",
    "LookupHubView",
    "MAIN_BUTTONS",
    "MAIN_CATEGORY_KEYS",
    "MAP_PAGE_SIZE",
    "build_categories_embed",
    "build_main_embed",
    "build_map_grid_buttons",
    "build_map_grid_embed",
    "clamp_page",
    "ensure_lookup_hub_panel",
    "load_lookup_hub_state",
    "lookup_panel_status_text",
    "map_page_count",
    "publish_lookup_panel",
    "register_lookup_hub_view",
    "save_lookup_hub_state",
    "short_label",
]
