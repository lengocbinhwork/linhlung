"""Bảng **Tra Cứu** — Persistent View cố định (ghim) cho kênh tra cứu.

Thiết kế theo đúng khuôn ``core/admin_panel.py``:

* ``LookupHubView`` là **View cố định** (``timeout=None``), gồm đúng **4 menu
  chọn** (``discord.ui.Select``) với ``custom_id`` cố định:
  ``linhlung:lookup:sel:{game,profile,ai,help}``.
* Mỗi lựa chọn trả kết quả **ephemeral**; bấm trên bảng đã ghim không bao giờ
  sửa tin công khai, nên kênh tra cứu không bị trôi.
* Lưới bản đồ dùng nút ephemeral riêng (tối đa 20 bản đồ/trang); chi tiết bản đồ
  dùng ``build_fts_embed`` để có nút **Trước / Sau**.
* Không có lệnh/nút quản trị nào trong bảng người dùng.

Toàn bộ dữ liệu lấy từ :mod:`core.lookup_service`. Các thao tác đọc dữ liệu
(FTS, JSON, kho tri thức) chạy trong ``asyncio.to_thread``; Embed và
``KnowledgePaginationView`` luôn được dựng trên event loop chính.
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
    build_bang_quynh_embed,
    build_events_embed,
    build_fts_embed,
    build_help_embed,
    build_keyword_result_embed,
    build_lines_embed,
    build_map_detail_text,
    collect_bang_quynh_lines,
    collect_keyword_lines,
    get_category,
    knowledge_lines,
    list_map_names,
    search_category_fts,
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

#: Tiền tố custom_id của bảng Tra Cứu.
LOOKUP_ID_PREFIX = "linhlung:lookup:"
#: Tên cũ giữ tương thích với state/publisher và mã bên ngoài.
LOOKUPHUB_TITLE = "🔎 BẢNG TRA CỨU LINH LUNG"
LOOKUPHUB_STATE_FILE = os.path.join(DATA_DIR, "lookuphub_state.json")
#: Thời gian sống của bảng con (tin ephemeral ~15 phút).
SUBVIEW_TIMEOUT = 900.0
#: Số bản đồ tối đa trên một trang lưới nút.
MAP_PAGE_SIZE = 20
#: Nhóm đã có nút riêng ở bảng chính (không lặp lại ở lưới "Tri Thức").

#: 4 custom_id cố định — Discord giới hạn 25 option/menu và 5 hàng/message.
SEL_GAME_ID = LOOKUP_ID_PREFIX + "sel:game"
SEL_PROFILE_ID = LOOKUP_ID_PREFIX + "sel:profile"
SEL_AI_ID = LOOKUP_ID_PREFIX + "sel:ai"
SEL_HELP_ID = LOOKUP_ID_PREFIX + "sel:help"

GAME_PLACEHOLDER = "🧭 Tra cứu Nghịch Thủy Hàn — chọn chủ đề…"
PROFILE_PLACEHOLDER = "🪪 Hồ sơ, Vai trò & Sự kiện — chọn mục…"
AI_PLACEHOLDER = "🤖 Hỏi AI & Tìm nhanh — chọn nhân vật/công cụ…"
HELP_PLACEHOLDER = "📖 Trợ giúp & Danh sách lệnh — chọn mục…"


# ==============================================================================
# 1. KHAI BÁO MENU (dữ liệu thuần, test được không cần discord)
# ==============================================================================
@dataclass(frozen=True)
class LookupOptionSpec:
    """Một dòng trong menu chọn của bảng Tra Cứu."""

    key: str
    label: str
    emoji: str
    description: str
    action: str
    category: str = ""
    command: str = ""
    character: str = ""


GAME_OPTIONS: tuple[LookupOptionSpec, ...] = (
    LookupOptionSpec("ky_ngo", "Kỳ Ngộ", "🧭", "Lưới bản đồ Kỳ Ngộ", "grid", category="ky_ngo"),
    LookupOptionSpec("nhan_gian", "Nhân Gian", "🏯", "Lưới bản đồ Nhân Gian", "grid", category="nhan_gian"),
    LookupOptionSpec("thanh_tuu", "Thành Tựu", "🏅", "Lưới bản đồ Thành Tựu", "grid", category="thanh_tuu"),
    LookupOptionSpec("tham_hiem", "Thám Hiểm", "🗺️", "Lưới bản đồ Thám Hiểm", "grid", category="tham_hiem"),
    LookupOptionSpec("cot_truyen", "Cốt Truyện", "📜", "Lưới điểm Cốt Truyện", "grid", category="cot_truyen"),
    LookupOptionSpec("dau_chan", "Dấu Chân", "👣", "Lưới bản đồ Dấu Chân", "grid", category="dau_chan"),
    LookupOptionSpec("phong_vat", "Phong Vật", "❄️", "Lưới bản đồ Phong Vật", "grid", category="phong_vat"),
    LookupOptionSpec("nghe_nghiep", "Nghề Nghiệp", "🎣", "Lưới bản đồ Nghề Nghiệp", "grid", category="nghe_nghiep"),
    LookupOptionSpec("tim_khoa", "Tìm Từ Khóa", "🔎", "Tra từ khóa toàn kho tri thức", "modal:keyword"),
    LookupOptionSpec("skienthuc", "Kho Tri Thức", "🧠", "Tổng hợp tri thức đã học", "cmd", command="skienthuc"),
)

PROFILE_OPTIONS: tuple[LookupOptionSpec, ...] = (
    LookupOptionSpec("svaitro", "Vai Trò", "🪪", "Vai trò & lưu phái", "cmd", command="svaitro"),
    LookupOptionSpec("shoso", "Hồ Sơ", "📇", "Hồ sơ cá nhân", "cmd", command="shoso"),
    LookupOptionSpec("sbxhchat", "BXH Chat", "💬", "Bảng xếp hạng tương tác", "bxh:chat"),
    LookupOptionSpec("su_kien", "Sự Kiện", "📅", "Lịch sự kiện bang", "event"),
    LookupOptionSpec("bang_quynh", "Bảng Quỳnh", "❄️", "Các mục Băng Quỳnh", "bang_quynh"),
)

AI_OPTIONS: tuple[LookupOptionSpec, ...] = (
    LookupOptionSpec("ai_main", "Hỏi Linh Lung", "🤖", "Hỏi AI mặc định (ngẫu nhiên)", "modal:ai"),
    LookupOptionSpec("ai_char2", "Hỏi Mị Tỷ", "🌙", "Hỏi Mị Tỷ (char_2)", "modal:ai", character="char_2"),
    LookupOptionSpec("ai_char1", "Hỏi Jessica", "☀️", "Hỏi Jessica (char_1)", "modal:ai", character="char_1"),
    LookupOptionSpec("tim_thu", "Tìm Thư", "📜", "Tra nhanh kho tri thức", "modal:timthu"),
    LookupOptionSpec("tim_khoa", "Tìm Từ Khóa", "🔎", "Tra từ khóa toàn kho", "modal:keyword"),
)

HELP_OPTIONS: tuple[LookupOptionSpec, ...] = (
    LookupOptionSpec("help_all", "Hướng Dẫn Chung", "📖", "Toàn bộ lệnh & cách dùng", "help:all"),
    LookupOptionSpec("help_lookup", "Hướng Dẫn Tra Cứu", "🔎", "Cách dùng 4 menu tra cứu", "help:lookup"),
    LookupOptionSpec("help_prefix", "Lệnh Tiền Tố", "⌨️", "Lệnh s/S (không có dấu _)", "help:prefix"),
    LookupOptionSpec("help_slash", "Lệnh Slash", "💬", "Các lệnh /… liên quan", "help:slash"),
)

OPTIONS_BY_ID: dict[str, tuple[LookupOptionSpec, ...]] = {
    SEL_GAME_ID: GAME_OPTIONS,
    SEL_PROFILE_ID: PROFILE_OPTIONS,
    SEL_AI_ID: AI_OPTIONS,
    SEL_HELP_ID: HELP_OPTIONS,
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


@dataclass(frozen=True)
class LookupButtonSpec:
    """Mô tả một nút của lưới bản đồ."""

    key: str
    label: str
    emoji: str
    style: str
    action: str
    category: str = ""
    map_name: str = ""
    page: int = 0
    row: int = 0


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
                category=category_key,
                map_name=name,
                page=page,
                row=idx // 5,
            )
        )
    nav_row = min(4, (len(chunk) + 4) // 5)
    total_pages = map_page_count(names)
    if total_pages > 1:
        if page > 0:
            specs.append(
                LookupButtonSpec("navtruoc", "Trang trước", "⬅️", "secondary", "page", category=category_key, page=page - 1, row=nav_row)
            )
        if page < total_pages - 1:
            specs.append(
                LookupButtonSpec("navsau", "Trang sau", "➡️", "primary", "page", category=category_key, page=page + 1, row=nav_row)
            )
    specs.append(LookupButtonSpec("quaylai", "Quay lại", "⬅️", "secondary", "back", category=category_key, page=page, row=nav_row))
    return tuple(specs)


# ==============================================================================
# 3. EMBED
# ==============================================================================
def build_main_embed() -> Any:
    """Embed bảng chính — mô tả đúng 4 menu, không quảng cáo lệnh đã chuyển đi."""
    if discord is None:  # pragma: no cover
        return None
    desc = (
        "Bảng **cố định** tại kênh này. Chọn một mục trong **4 menu bên dưới** — "
        "kết quả trả **ẩn (ephemeral)** ngay tại chỗ, không trôi kênh.\n\n"
        "🧭 **Tra cứu Nghịch Thủy Hàn** — Kỳ Ngộ, Nhân Gian, Thành Tựu, Thám Hiểm, "
        "Cốt Truyện, Dấu Chân, Phong Vật, Nghề Nghiệp mở **lưới bản đồ**; thư mục "
        "`data/<mục>/` chưa có JSON thì tự tra theo chủ đề. Có thêm Tìm từ khóa, Kho tri thức.\n"
        "🪪 **Hồ sơ, Vai trò & Sự kiện** — Vai trò, Hồ sơ, BXH Chat, Sự kiện, Bảng Quỳnh.\n"
        "🤖 **Hỏi AI & Tìm nhanh** — Hỏi Linh Lung, Mị Tỷ, Jessica; Tìm thư; Tìm từ khóa.\n"
        "📖 **Trợ giúp & Danh sách lệnh** — hướng dẫn chung, tra cứu, lệnh tiền tố `s`/`S`, lệnh slash.\n\n"
        "Dữ liệu dùng chung với `/kyngo`, `/nhangian`, `/su_kien`, `/hoi_ai`, `/tim_thu`, "
        "`/bang_quynh` nên luôn khớp lệnh slash. Các mục kinh tế — việc làm đã chuyển sang "
        "bảng **Giải Trí Đường**."
    )
    embed = discord.Embed(title=LOOKUPHUB_TITLE, description=desc[:4000], color=0x1D4ED8)
    embed.set_footer(text="Linh Lung Lookup Hub · Persistent View · /setup_lookup_panel để làm mới")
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
    body = "Chọn bản đồ trong menu bên dưới để xem chi tiết."
    embed = discord.Embed(
        title=f"{emoji} {label.upper()} — {len(names)} mục",
        description=body[:3800],
        color=category.color if category else 0x1D4ED8,
    )
    if total_pages > 1:
        embed.set_footer(text=f"Trang {page + 1}/{total_pages} · bấm nút để xem chi tiết")
    else:
        embed.set_footer(text="Chọn bản đồ để xem chi tiết")
    return embed


def _build_help_lookup_embed() -> Any:
    if discord is None:  # pragma: no cover
        return None
    desc = (
        "**Cách dùng bảng Tra Cứu**\n"
        "1. Chọn một mục trong 4 menu bên dưới.\n"
        "2. Kết quả luôn trả **ẩn (ephemeral)** — chỉ bạn thấy.\n"
        "3. Cả 8 mục dữ liệu (Kỳ Ngộ, Nhân Gian, Thành Tựu, Thám Hiểm, Cốt Truyện, "
        "Dấu Chân, Phong Vật, Nghề Nghiệp) mở **lưới bản đồ**; bấm một bản đồ để xem "
        "chi tiết (nút **◀ Trước / Sau ▶** khi nhiều trang).\n"
        "4. Khi `data/<mục>/` chưa có tệp JSON, mục đó tự **tra theo chủ đề** trong kho "
        "tri thức thay vì báo trống.\n"
        "5. Hồ sơ: Vai trò, Hồ sơ, BXH Chat, Sự kiện, Bảng Quỳnh.\n"
        "6. Hỏi AI: chọn nhân vật rồi nhập câu hỏi; Tìm thư/Tìm từ khóa tra kho tri thức.\n\n"
        "Bảng không có lệnh quản trị. Dữ liệu dùng chung với slash command tương ứng."
    )
    embed = discord.Embed(title="📖 Hướng dẫn Tra Cứu", description=desc[:4000], color=0x1D4ED8)
    return embed


def _build_help_prefix_embed() -> Any:
    if discord is None:  # pragma: no cover
        return None
    desc = (
        "**Lệnh tiền tố dùng `s` hoặc `S` — KHÔNG có dấu `_`**\n\n"
        "**Tra cứu / hồ sơ**\n"
        "`svaitro` • `shoso` • `skienthuc` • `sbxhchat`\n"
        "(Sự kiện & Bảng Quỳnh dùng menu hoặc lệnh slash tương ứng.)\n\n"
        "**Giải trí / kinh tế** (bảng Giải Trí Đường)\n"
        "`sdiemdanh` • `svi` • `snv` • `stui` • `sstreak` • `sticket` • `sls` • `spc` • `scap` • `stanthu`\n"
        "`scauca` • `sdaomo` • `ssanthu` • `schatcay` • `sluyenkim` • `scd` • `sbosuutam` • `stkcauca`\n"
        "`scuahang` • `smua` • `sban` • `snganhang` • `smotk` • `sgui` • `srut` • `svay` • `strano`\n"
        "`stungxu ngua|sap <số>` • `staixiu tai|xiu <số>` • `sanxin`\n\n"
        "Gõ đúng tên lệnh, không thêm dấu gạch dưới."
    )
    embed = discord.Embed(title="⌨️ Lệnh tiền tố s/S", description=desc[:4000], color=0x0F766E)
    return embed


def _build_help_slash_embed() -> Any:
    if discord is None:  # pragma: no cover
        return None
    desc = (
        "**Slash command tra cứu**\n"
        "`/kyngo` • `/nhangian` • `/su_kien` • `/hoi_ai` • `/tim_thu` • `/bang_quynh`\n"
        "`/cap` • `/bxh_chat` • `/setup_lookup_panel`\n\n"
        "Slash và bảng dùng chung dữ liệu, nên kết quả luôn khớp nhau.\n"
        "Kinh tế — cổ phiếu — việc làm dùng bảng **Giải Trí Đường** hoặc lệnh tiền tố `s`/`S`."
    )
    embed = discord.Embed(title="💬 Lệnh Slash", description=desc[:4000], color=0x7C3AED)
    return embed


# ==============================================================================
# 4. HÀM GỬI KẾT QUẢ (dữ liệu trong to_thread, UI trên main loop)
# ==============================================================================
async def _reply_topic(interaction: Any, category_key: str) -> None:
    category = get_category(category_key)
    topic = (category.topic if category else "") or category_key
    await defer_ephemeral(interaction)
    lines = await asyncio.to_thread(collect_keyword_lines, topic)
    embed, view = build_keyword_result_embed(
        topic,
        owner_id=int(getattr(interaction.user, "id", 0) or 0),
        lines=lines,
    )
    await reply_ephemeral(interaction, embed=embed, view=view)


async def _reply_map(interaction: Any, category_key: str, map_name: str) -> None:
    await defer_ephemeral(interaction)
    hits = await asyncio.to_thread(search_category_fts, category_key, map_name, limit=100)
    owner_id = int(getattr(interaction.user, "id", 0) or 0)
    if hits:
        # View phân trang được tạo trong build_fts_embed, tức trên event loop chính.
        embed, view = build_fts_embed(category_key, map_name, owner_id=owner_id, hits=hits)
        await reply_ephemeral(interaction, embed=embed, view=view)
        return
    text = await asyncio.to_thread(build_map_detail_text, category_key, map_name)
    category = get_category(category_key)
    if discord is None:  # pragma: no cover
        return
    embed = discord.Embed(
        title=f"{category.emoji if category else '📄'} {map_name}",
        description=text[:4000],
        color=category.color if category else 0x1D4ED8,
    )
    await reply_ephemeral(interaction, embed=embed)


async def _reply_events(interaction: Any) -> None:
    await defer_ephemeral(interaction)
    embed = await asyncio.to_thread(build_events_embed)
    await reply_ephemeral(interaction, embed=embed)


async def _reply_bxh_chat(interaction: Any) -> None:
    await defer_ephemeral(interaction)
    embed = await asyncio.to_thread(build_activity_leaderboard_embed)
    await reply_ephemeral(interaction, embed=embed)


async def _reply_bang_quynh(interaction: Any) -> None:
    await defer_ephemeral(interaction)
    lines = await asyncio.to_thread(collect_bang_quynh_lines)
    embed, view = build_bang_quynh_embed(
        owner_id=int(getattr(interaction.user, "id", 0) or 0),
        lines=lines,
    )
    await reply_ephemeral(interaction, embed=embed, view=view)


async def _reply_tim_thu(interaction: Any, keyword: str) -> None:
    q = str(keyword or "").strip()
    if not q:
        await reply_ephemeral(interaction, "⚠️ Chưa nhập từ khóa.")
        return
    await defer_ephemeral(interaction)
    lines = await asyncio.to_thread(knowledge_lines, q, limit=100)
    embed, view = build_lines_embed(
        lines,
        f"📜 Tìm thư — `{q}`",
        owner_id=int(getattr(interaction.user, "id", 0) or 0),
        color=0xA855F7,
    )
    await reply_ephemeral(interaction, embed=embed, view=view)


async def _show_main_menu(interaction: Any) -> None:
    await show_ephemeral(interaction, embed=build_main_embed(), view=LookupHubView(ephemeral=True))


async def _show_map_grid(
    interaction: Any, category_key: str, page: int = 0, names: Sequence[str] | None = None
) -> None:
    if names is None:
        names = await asyncio.to_thread(list_map_names, category_key)
    page = clamp_page(page, names)
    await show_ephemeral(
        interaction,
        embed=build_map_grid_embed(category_key, page, names),
        view=MapGridView(category_key, page, names),
    )


# ==============================================================================
# 5. VIEW + MODAL
# ==============================================================================
if discord is not None:
    _STYLES = {
        "primary": discord.ButtonStyle.primary,
        "secondary": discord.ButtonStyle.secondary,
        "success": discord.ButtonStyle.success,
        "danger": discord.ButtonStyle.danger,
    }

    def _select_options(specs: tuple[LookupOptionSpec, ...]) -> list[Any]:
        """Chuyển spec thành ``SelectOption``, cắt đúng giới hạn 100 ký tự."""
        return [
            discord.SelectOption(
                label=spec.label[:100],
                value=spec.key[:100],
                description=spec.description[:100] or None,
                emoji=spec.emoji or None,
            )
            for spec in specs[:25]
        ]

    class _LookupSelect(discord.ui.Select):
        """Menu chọn dùng chung: tra spec theo ``value`` rồi nhờ View định tuyến."""

        def __init__(
            self,
            specs: tuple[LookupOptionSpec, ...],
            *,
            custom_id: str,
            placeholder: str,
            row: int,
        ) -> None:
            super().__init__(
                placeholder=placeholder,
                min_values=1,
                max_values=1,
                options=_select_options(specs),
                custom_id=custom_id,
                row=row,
            )
            self.specs_by_key = {spec.key: spec for spec in specs}

        async def callback(self, interaction: Any) -> None:
            view = self.view
            if view is None:  # pragma: no cover
                return
            spec = self.specs_by_key.get(str(self.values[0] if self.values else ""))
            if spec is None:  # pragma: no cover - Discord chỉ gửi value hợp lệ
                return
            await view.handle_action(interaction, spec)

    class LookupGameSelect(_LookupSelect):
        def __init__(self) -> None:
            super().__init__(GAME_OPTIONS, custom_id=SEL_GAME_ID, placeholder=GAME_PLACEHOLDER, row=0)

    class LookupProfileSelect(_LookupSelect):
        def __init__(self) -> None:
            super().__init__(PROFILE_OPTIONS, custom_id=SEL_PROFILE_ID, placeholder=PROFILE_PLACEHOLDER, row=1)

    class LookupAISelect(_LookupSelect):
        def __init__(self) -> None:
            super().__init__(AI_OPTIONS, custom_id=SEL_AI_ID, placeholder=AI_PLACEHOLDER, row=2)

    class LookupHelpSelect(_LookupSelect):
        def __init__(self) -> None:
            super().__init__(HELP_OPTIONS, custom_id=SEL_HELP_ID, placeholder=HELP_PLACEHOLDER, row=3)

    def _char_name(key: str) -> str:
        try:
            chars = (get_characters_config() or {}).get("characters") or {}
            return str((chars.get(key) or {}).get("name") or key)
        except UI_ERRORS:  # pragma: no cover
            return key

    def _resolve_character_key(raw: str) -> str:
        token = str(raw or "").strip().lower()
        if not token:
            return ""
        try:
            chars = (get_characters_config() or {}).get("characters") or {}
        except UI_ERRORS:  # pragma: no cover
            return token
        if token in chars:
            return token
        for key, info in chars.items():
            if str((info or {}).get("name") or key).strip().lower() == token:
                return str(key)
        return token

    class AIQuestionModal(discord.ui.Modal):
        """Hỏi AI — **chỉ TextInput** (Discord không cho menu trong Modal).

        Nhân vật được truyền từ menu thứ 3 qua ``character_key``; nếu mở từ nơi
        khác thì có thêm ô nhập tên nhân vật tùy chọn.
        """

        def __init__(self, character_key: str = "") -> None:
            self.character_key = str(character_key or "")
            title = "Hỏi AI Linh Lung"
            if self.character_key:
                title = f"Hỏi {_char_name(self.character_key)}"
            super().__init__(title=title[:45], timeout=300)
            self.char_input: Any = None
            if not self.character_key:
                self.char_input = discord.ui.TextInput(
                    label="Nhân vật trả lời (tùy chọn)",
                    placeholder="Jessica / Mị Tỷ / char_1 / char_2",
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
            char_key = self.character_key
            if char_key == "" and self.char_input is not None:
                char_key = _resolve_character_key(str(self.char_input.value or ""))
            sender = str(getattr(interaction.user, "display_name", None) or getattr(interaction.user, "name", None) or "?")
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
            # Chỉ lấy dữ liệu trong thread; Embed/View dựng ở main loop bên dưới.
            lines = await asyncio.to_thread(collect_keyword_lines, keyword)
            embed, view = build_keyword_result_embed(
                keyword,
                owner_id=int(getattr(interaction.user, "id", 0) or 0),
                lines=lines,
            )
            await reply_ephemeral(interaction, embed=embed, view=view)

    class TimThuModal(discord.ui.Modal):
        """Tra nhanh kho tri thức (tương đương ``/tim_thu``)."""

        def __init__(self) -> None:
            super().__init__(title="Tìm thư", timeout=180)
            self.keyword_input: Any = discord.ui.TextInput(
                label="Từ khóa / tên mục",
                placeholder="Ví dụ: Bạch Đế Thành, bang chiến…",
                max_length=100,
                required=True,
            )
            self.add_item(self.keyword_input)

        async def on_submit(self, interaction: Any) -> None:
            keyword = str(self.keyword_input.value or "").strip()
            if not keyword:
                await reply_ephemeral(interaction, "⚠️ Chưa nhập từ khóa.")
                return
            await _reply_tim_thu(interaction, keyword)

    class LookupHubView(discord.ui.View):
        """Bảng chính Persistent (``timeout=None``) hoặc menu con ephemeral."""

        def __init__(self, kind: str = "main", *, ephemeral: bool = False) -> None:
            self.kind = kind or "main"
            super().__init__(timeout=SUBVIEW_TIMEOUT if ephemeral else None)
            self.add_item(LookupGameSelect())
            self.add_item(LookupProfileSelect())
            self.add_item(LookupAISelect())
            self.add_item(LookupHelpSelect())

        async def handle_action(self, interaction: Any, spec: LookupOptionSpec) -> None:
            action = str(getattr(spec, "action", "") or "")
            try:
                if action in ("grid", "grid_or_topic"):
                    category = str(getattr(spec, "category", "") or "")
                    names = await asyncio.to_thread(list_map_names, category)
                    if names:
                        await _show_map_grid(interaction, category, 0, names=names)
                    else:
                        # Thư mục data/<key>/ chưa có JSON: fallback tra theo chủ đề,
                        # không hiện trang lỗi trống.
                        await _reply_topic(interaction, category)
                    return
                if action == "topic":
                    await _reply_topic(interaction, str(getattr(spec, "category", "")))
                    return
                if action == "event":
                    await _reply_events(interaction)
                    return
                if action == "bxh:chat":
                    await _reply_bxh_chat(interaction)
                    return
                if action == "bang_quynh":
                    await _reply_bang_quynh(interaction)
                    return
                if action == "modal:ai":
                    await interaction.response.send_modal(AIQuestionModal(str(getattr(spec, "character", ""))))
                    return
                if action == "modal:keyword":
                    await interaction.response.send_modal(KeywordModal())
                    return
                if action == "modal:timthu":
                    await interaction.response.send_modal(TimThuModal())
                    return
                if action == "cmd":
                    await run_prefix_command(interaction, str(getattr(spec, "command", "")), scope=SCOPE_LOOKUP)
                    return
                if action == "help:all":
                    await reply_ephemeral(interaction, embed=build_help_embed())
                    return
                if action == "help:lookup":
                    await reply_ephemeral(interaction, embed=_build_help_lookup_embed())
                    return
                if action == "help:prefix":
                    await reply_ephemeral(interaction, embed=_build_help_prefix_embed())
                    return
                if action == "help:slash":
                    await reply_ephemeral(interaction, embed=_build_help_slash_embed())
                    return
                await reply_ephemeral(interaction, "⚠️ Mục này chưa được nối hành động.")
            except UI_ERRORS as err:  # ranh giới UI: luôn phản hồi, không để menu "chết"
                _log.info("%s", f"[LOOKUPHUB] Lỗi mục {action}: {err}")
                await reply_ephemeral(interaction, f"⚠️ Có lỗi khi xử lý mục này: {err}")

    class MapGridButton(discord.ui.Button):
        """Nút bản đồ/điều hướng trong lưới ephemeral."""

        def __init__(self, spec: LookupButtonSpec) -> None:
            custom_id = f"{LOOKUP_ID_PREFIX}map:{spec.category}:{spec.page}:{spec.key}"[:100]
            super().__init__(
                label=spec.label,
                emoji=spec.emoji,
                style=_STYLES.get(spec.style, discord.ButtonStyle.secondary),
                row=spec.row,
                custom_id=custom_id,
            )
            self.spec = spec
            self.action = spec.action
            self.category = spec.category
            self.map_name = spec.map_name
            self.page = spec.page

        async def callback(self, interaction: Any) -> None:
            view = self.view
            if view is None:  # pragma: no cover
                return
            await view.handle_action(interaction, self)

    class MapGridSelect(discord.ui.Select):
        """Menu chọn bản đồ gọn gàng thay cho lưới 17-20 nút."""

        def __init__(self, category_key: str, page: int, map_specs: Sequence[LookupButtonSpec]) -> None:
            options = [
                discord.SelectOption(
                    label=str(spec.label)[:100],
                    value=str(spec.map_name)[:100],
                    emoji=spec.emoji,
                )
                for spec in list(map_specs)[:25]
            ]
            super().__init__(
                placeholder="🗺️ Chọn bản đồ để xem chi tiết…",
                min_values=1,
                max_values=1,
                options=options,
                row=0,
                custom_id=f"{LOOKUP_ID_PREFIX}mapsel:{category_key}:{page}"[:100],
            )
            self.category = category_key

        async def callback(self, interaction: Any) -> None:
            if not self.values:
                return
            await _reply_map(interaction, self.category, str(self.values[0]))

    class MapGridView(discord.ui.View):
        """Menu chọn bản đồ ephemeral (1 Select + nút điều hướng)."""

        def __init__(self, category_key: str, page: int = 0, names: Sequence[str] | None = None) -> None:
            super().__init__(timeout=SUBVIEW_TIMEOUT)
            self.category = category_key
            self.page = int(page or 0)
            self.names = list(names or [])
            specs = build_map_grid_buttons(category_key, self.page, self.names)
            map_specs = [s for s in specs if s.action == "map"]
            nav_specs = [s for s in specs if s.action != "map"]
            if map_specs:
                self.add_item(MapGridSelect(category_key, self.page, map_specs))
            nav_row = 1 if map_specs else 0
            for spec in nav_specs:
                nav_spec = __import__('dataclasses').replace(spec, row=nav_row)
                self.add_item(MapGridButton(nav_spec))

        async def handle_action(self, interaction: Any, item: MapGridButton) -> None:
            action = str(getattr(item, "action", "") or "")
            try:
                if action == "back":
                    await _show_main_menu(interaction)
                    return
                if action == "page":
                    await _show_map_grid(interaction, self.category, int(getattr(item, "page", 0)))
                    return
                if action == "map":
                    await _reply_map(interaction, self.category, str(getattr(item, "map_name", "")))
                    return
                await reply_ephemeral(interaction, "⚠️ Nút này chưa được nối hành động.")
            except UI_ERRORS as err:
                _log.info("%s", f"[LOOKUPHUB] Lỗi lưới {action}: {err}")
                await reply_ephemeral(interaction, f"⚠️ Có lỗi khi xử lý lưới bản đồ: {err}")

else:  # pragma: no cover - môi trường không có discord.py
    LookupGameSelect = None  # type: ignore[assignment,misc]
    LookupProfileSelect = None  # type: ignore[assignment,misc]
    LookupAISelect = None  # type: ignore[assignment,misc]
    LookupHelpSelect = None  # type: ignore[assignment,misc]
    LookupHubView = None  # type: ignore[assignment,misc]
    MapGridView = None  # type: ignore[assignment,misc]
    AIQuestionModal = None  # type: ignore[assignment,misc]
    KeywordModal = None  # type: ignore[assignment,misc]
    TimThuModal = None  # type: ignore[assignment,misc]


# ==============================================================================
# 6. ĐĂNG / LÀM MỚI / ĐĂNG KÝ PERSISTENT VIEW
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
    "AI_OPTIONS",
    "AIQuestionModal",
    "GAME_OPTIONS",
    "GAME_PLACEHOLDER",
    "HELP_OPTIONS",
    "LOOKUPHUB_STATE_FILE",
    "LOOKUPHUB_TITLE",
    "LOOKUP_ID_PREFIX",
    "LookupHubView",
    "LookupOptionSpec",
    "MAP_PAGE_SIZE",
    "MapGridView",
    "PROFILE_OPTIONS",
    "SEL_AI_ID",
    "SEL_GAME_ID",
    "SEL_HELP_ID",
    "SEL_PROFILE_ID",
    "SUBVIEW_TIMEOUT",
    "KeywordModal",
    "TimThuModal",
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
