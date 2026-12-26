"""Bảng **Giải Trí Đường** — Persistent View cố định (ghim) với nút bấm ephemeral.

Thiết kế theo đúng quy ước của ``core/admin_panel.py``:

* ``GameHubView`` là **View cố định** (``timeout=None``, toàn bộ nút có ``custom_id``
  dạng ``linhlung:gamehub:<nhom>:<hanhdong>``) được ``bot.add_view`` lại mỗi lần
  khởi động, nên nút vẫn sống sau restart.
* Bấm nhóm (``📅 Hằng ngày`` / ``🎣 Lao động`` / ``🏦 Kinh tế`` / ``🎲 Minigame``) sẽ
  **đè lên tin ẩn đang mở** để mở bảng con — không đăng thêm tin, không trôi kênh.
* Mọi kết quả lệnh đều **ephemeral**. Chỉ hai ngoại lệ công khai (tự xoá sau 15'):
  ``sanxin`` (để người khác bấm nút tặng) và thông báo **jackpot** của minigame.
* Không có nút quản trị nào trong bảng này; không giới hạn ``ADMIN_USER_IDS`` cho
  người chơi, nhưng giãn cách vẫn do handler cũ (theo ``user_id``) quyết định.

Bảng tái dùng 100% handler lệnh tiền tố cũ qua :mod:`core.hub_commands`.
"""
from __future__ import annotations

import asyncio
import io
import os
from dataclasses import dataclass
from typing import Any

from community.community_features import (
    _TAIXIU_ROUNDS,
    _build_taixiu_panel_text,
    _make_taixiu_view,
    _render_quick_bet_panel,
)
from community.community_games import get_game_prefs, save_game_prefs
from community.game_panels import GAME_LIMITS, _launch_panel
from community.game_ui import QuickBetConfigView, _parse_amount_token
from core.hub_commands import (
    SCOPE_GAME,
    resolve_member,
    run_prefix_command,
    run_public_sanxin,
)
from core.lookup_service import build_help_embed, build_job_listing_embed, build_stock_payload
from economy.job_ui import build_employee_home_embed
from shared.config import DATA_DIR, GOSSIP_CHANNEL_ID
from shared.errors import DISCORD_ERRORS, DISCORD_VIEW_ERRORS, UI_ERRORS
from shared.interaction_shim import EphemeralChannel, defer_ephemeral, reply_ephemeral, show_ephemeral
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

_log = get_logger("game_hub_panel")

#: Tiền tố custom_id (không dùng dấu ``_`` cho khóa mới).
GAMEHUB_ID_PREFIX = "linhlung:gamehub:"
GAMEHUB_TITLE = "🎮 BẢNG GIẢI TRÍ ĐƯỜNG"
GAMEHUB_STATE_FILE = os.path.join(DATA_DIR, "gamehub_state.json")
#: Thời gian sống của bảng con (tin ephemeral ~15 phút).
SUBVIEW_TIMEOUT = 900.0


# ==============================================================================
# 1. KHAI BÁO NÚT (dữ liệu thuần, test được không cần discord)
# ==============================================================================
@dataclass(frozen=True)
class HubButtonSpec:
    """Mô tả một nút: nhóm hiển thị, hành động và lệnh tiền tố tương ứng."""

    key: str
    label: str
    emoji: str
    style: str
    action: str
    command: str = ""
    row: int = 0


#: Bảng chính: 4 nhóm + 5 nút bấm nhanh + 3 nút tiện ích.
MAIN_BUTTONS: tuple[HubButtonSpec, ...] = (
    HubButtonSpec("hangngay", "Hằng ngày", "📅", "primary", "sub:daily", row=0),
    HubButtonSpec("laodong", "Lao động", "🎣", "success", "sub:work", row=0),
    HubButtonSpec("kinhte", "Kinh tế", "🏦", "primary", "sub:economy", row=0),
    HubButtonSpec("minigame", "Minigame", "🎲", "danger", "sub:mini", row=0),
    HubButtonSpec("diemdanh", "Điểm danh", "📅", "success", "cmd", "sdiemdanh", row=1),
    HubButtonSpec("vi", "Ví", "💰", "primary", "cmd", "svi", row=1),
    HubButtonSpec("cauca", "Câu cá", "🎣", "success", "cmd", "scauca", row=1),
    HubButtonSpec("daomo", "Đào mỏ", "⛏️", "primary", "cmd", "sdaomo", row=1),
    HubButtonSpec("nv", "Nhiệm vụ", "📜", "secondary", "cmd", "snv", row=1),
    HubButtonSpec("bxhxu", "BXH Xu", "🏆", "secondary", "cmd", "sbxhxu", row=2),
    HubButtonSpec("anxin", "Xin xu", "🥣", "secondary", "public:sanxin", "sanxin", row=2),
    HubButtonSpec("trogiup", "Trợ giúp", "❓", "secondary", "help", row=2),
)

DAILY_BUTTONS: tuple[HubButtonSpec, ...] = (
    HubButtonSpec("diemdanh", "Điểm danh", "📅", "success", "cmd", "sdiemdanh", row=0),
    HubButtonSpec("vi", "Ví", "💰", "primary", "cmd", "svi", row=0),
    HubButtonSpec("nv", "Nhiệm vụ", "📜", "secondary", "cmd", "snv", row=0),
    HubButtonSpec("tui", "Túi đồ", "🎒", "secondary", "cmd", "stui", row=0),
    HubButtonSpec("streak", "Chuỗi", "🔥", "secondary", "cmd", "sstreak", row=0),
    HubButtonSpec("ticket", "Vé", "🎟️", "secondary", "cmd", "sticket", row=1),
    HubButtonSpec("lichsu", "Lịch sử", "🧾", "secondary", "cmd", "sls", row=1),
    HubButtonSpec("pc", "Cấp PC", "🖥️", "secondary", "cmd", "spc", row=1),
    HubButtonSpec("cap", "Cấp độ", "📈", "secondary", "cmd", "scap", row=1),
    HubButtonSpec("tanthu", "Tân thủ", "🎁", "success", "cmd", "stanthu", row=1),
    HubButtonSpec("anxin", "Xin xu", "🥣", "secondary", "public:sanxin", "sanxin", row=2),
    HubButtonSpec("bxhxu", "BXH Xu", "🏆", "secondary", "cmd", "sbxhxu", row=2),
    HubButtonSpec("bxhfish", "BXH Cá", "🐟", "secondary", "cmd", "sbxhfish", row=2),
    HubButtonSpec("trogiup", "Trợ giúp", "❓", "secondary", "help", row=2),
    HubButtonSpec("bio", "Sửa Bio", "✏️", "primary", "modal:bio", row=3),
    HubButtonSpec("quaylai", "Quay lại", "⬅️", "secondary", "back", row=3),
)

WORK_BUTTONS: tuple[HubButtonSpec, ...] = (
    HubButtonSpec("cauca", "Câu cá", "🎣", "success", "cmd", "scauca", row=0),
    HubButtonSpec("daomo", "Đào mỏ", "⛏️", "success", "cmd", "sdaomo", row=0),
    HubButtonSpec("santhu", "Săn thú", "🐺", "success", "cmd", "ssanthu", row=0),
    HubButtonSpec("chatcay", "Chặt cây", "🌳", "success", "cmd", "schatcay", row=0),
    HubButtonSpec("luyenkim", "Luyện kim", "🔥", "primary", "cmd", "sluyenkim", row=0),
    HubButtonSpec("cd", "Giãn cách", "⏱️", "secondary", "cmd", "scd", row=1),
    HubButtonSpec("bosuutam", "Bộ sưu tầm", "🧩", "secondary", "cmd", "sbosuutam", row=1),
    HubButtonSpec("tkcauca", "Thống kê cá", "📊", "secondary", "cmd", "stkcauca", row=1),
    HubButtonSpec("vieclam", "Việc làm", "💼", "primary", "job:home", row=1),
    HubButtonSpec("chonnghe", "Chọn nghề", "🏢", "primary", "job:hub", row=1),
    HubButtonSpec("banca", "Bán cá", "🐟", "danger", "cmd", "sbanca", row=2),
    HubButtonSpec("banmo", "Bán quặng", "🪨", "danger", "cmd", "sbanmo", row=2),
    HubButtonSpec("banthu", "Bán thú", "🦴", "danger", "cmd", "sbanthu", row=2),
    HubButtonSpec("bango", "Bán gỗ", "🪵", "danger", "cmd", "sbango", row=2),
    HubButtonSpec("quaylai", "Quay lại", "⬅️", "secondary", "back", row=3),
)

ECONOMY_BUTTONS: tuple[HubButtonSpec, ...] = (
    HubButtonSpec("cuahang", "Cửa hàng", "🏪", "primary", "cmd", "scuahang", row=0),
    HubButtonSpec("mua", "Mua", "🛒", "success", "modal:mua", row=0),
    HubButtonSpec("ban", "Bán", "💸", "danger", "modal:ban", row=0),
    HubButtonSpec("tui", "Túi đồ", "🎒", "secondary", "cmd", "stui", row=0),
    HubButtonSpec("nganhang", "Ngân hàng", "🏦", "primary", "cmd", "snganhang", row=1),
    HubButtonSpec("motk", "Mở TK", "🧾", "success", "cmd", "smotk", row=1),
    HubButtonSpec("gui", "Gửi tiền", "📥", "success", "modal:gui", row=1),
    HubButtonSpec("rut", "Rút tiền", "📤", "danger", "modal:rut", row=1),
    HubButtonSpec("vay", "Vay", "🤝", "primary", "modal:vay", row=2),
    HubButtonSpec("trano", "Trả nợ", "💳", "success", "modal:trano", row=2),
    HubButtonSpec("tangxu", "Tặng xu", "🎁", "primary", "modal:tangxu", row=2),
    HubButtonSpec("chungkhoan", "Cổ phiếu", "📈", "secondary", "modal:chungkhoan", row=2),
    HubButtonSpec("quaylai", "Quay lại", "⬅️", "secondary", "back", row=3),
)

MINI_BUTTONS: tuple[HubButtonSpec, ...] = (
    HubButtonSpec("taixiu", "Tài Xỉu", "🎲", "danger", "minigame:taixiu", row=0),
    HubButtonSpec("baucua", "Bầu Cua", "🦀", "success", "minigame:baucua", row=0),
    HubButtonSpec("giaothong", "Đèn GT", "🚦", "primary", "minigame:giaothong", row=0),
    HubButtonSpec("caothap", "Cao Thấp", "🃏", "secondary", "minigame:caothap", row=0),
    HubButtonSpec("tungxu", "Tung xu", "🪙", "primary", "modal:tungxu", row=1),
    HubButtonSpec("cuocnhanh", "Cược nhanh", "⚡", "secondary", "quickbet", row=1),
    HubButtonSpec("quaylai", "Quay lại", "⬅️", "secondary", "back", row=2),
)

#: Toàn bộ nút theo nhóm (nhóm chính dùng cho Persistent View).
BUTTONS_BY_KIND: dict[str, tuple[HubButtonSpec, ...]] = {
    "main": MAIN_BUTTONS,
    "daily": DAILY_BUTTONS,
    "work": WORK_BUTTONS,
    "economy": ECONOMY_BUTTONS,
    "mini": MINI_BUTTONS,
}

#: Nhóm con mở từ bảng chính.
SUB_KINDS: dict[str, str] = {
    "daily": "📅 Hằng ngày — điểm danh, ví, nhiệm vụ, chuỗi, lịch sử…",
    "work": "🎣 Lao động — câu cá, đào mỏ, săn thú, luyện kim, việc làm, bán tài nguyên…",
    "economy": "🏦 Kinh tế — cửa hàng, ngân hàng, gửi/rút/vay/trả nợ, tặng xu, cổ phiếu…",
    "mini": "🎲 Minigame — Tài Xỉu, Bầu Cua, Đèn Giao Thông, Cao Thấp, Tung xu…",
}

#: Khóa hành động cần mở Modal (dùng cho test + kiểm tra không thiếu nối).
MODAL_ACTIONS: frozenset[str] = frozenset(
    {"modal:bio", "modal:mua", "modal:ban", "modal:gui", "modal:rut", "modal:vay", "modal:trano", "modal:tangxu", "modal:tungxu", "modal:chungkhoan"}
)

#: Không bao giờ có nút/lệnh quản trị trong bảng người chơi.
ADMIN_COMMAND_PREFIXES: tuple[str, ...] = (
    "sadmin",
    "sghim",
    "sforget",
    "ssetrate",
    "ssetuptable",
    "ssync",
    "scongxu",
    "struxu",
    "ssetup",
    "stopchat",
)


# ==============================================================================
# 2. EMBED
# ==============================================================================
def build_hub_embed(kind: str = "main") -> Any:
    """Embed mô tả bảng chính / bảng con (không phụ thuộc trạng thái người dùng)."""
    if discord is None:  # pragma: no cover
        return None
    if kind == "main":
        desc = (
            "Bảng **cố định** tại kênh này: tin được **ghim**, mọi kết quả trả **ẩn (ephemeral)** "
            "nên kênh Giải trí không bị trôi.\n\n"
            "📅 **Hằng ngày** — điểm danh, ví, nhiệm vụ, chuỗi, vé, lịch sử, bio\n"
            "🎣 **Lao động** — câu cá, đào mỏ, săn thú, chặt cây, luyện kim, việc làm, bán tài nguyên\n"
            "🏦 **Kinh tế** — cửa hàng, ngân hàng, gửi/rút/vay/trả nợ, tặng xu, cổ phiếu\n"
            "🎲 **Minigame** — Tài Xỉu, Bầu Cua, Đèn Giao Thông, Cao Thấp, tung xu, cược nhanh\n\n"
            "⚠️ Chỉ hai ngoại lệ được đăng **công khai** (tự xoá sau 15 phút): **Xin xu** "
            "và thông báo **jackpot** khi có người thắng lớn.\n"
        )
        title = GAMEHUB_TITLE
    else:
        desc = (
            f"{SUB_KINDS.get(kind, '')}\n\n"
            "Bấm nút bên dưới — kết quả trả **ẩn** và **không** làm mất bảng này.\n"
            "Nút **⬅️ Quay lại** để về bảng chính."
        )
        title = f"{GAMEHUB_TITLE} · {kind.upper()}"
    embed = discord.Embed(title=title, description=desc[:4000], color=0x0F766E)
    embed.set_footer(text="Linh Lung Game Hub · Persistent View · /setup_game_panel để làm mới")
    return embed


# ==============================================================================
# 3. NÚT BẤM
# ==============================================================================
if discord is not None:

    _STYLES = {
        "primary": discord.ButtonStyle.primary,
        "secondary": discord.ButtonStyle.secondary,
        "success": discord.ButtonStyle.success,
        "danger": discord.ButtonStyle.danger,
    }

    class HubButton(discord.ui.Button):
        """Nút mang theo ``action``/``command`` để View tự định tuyến."""

        def __init__(self, spec: HubButtonSpec, kind: str) -> None:
            super().__init__(
                label=spec.label,
                emoji=spec.emoji,
                style=_STYLES.get(spec.style, discord.ButtonStyle.secondary),
                row=spec.row,
                custom_id=f"{GAMEHUB_ID_PREFIX}{kind}:{spec.key}",
            )
            self.spec = spec
            self.action = spec.action
            self.command = spec.command
            self.kind = kind

        async def callback(self, interaction: Any) -> None:
            view = self.view
            if view is None:  # pragma: no cover - không xảy ra khi Discord gửi tương tác
                return
            await view.handle_action(interaction, self)

    # ==========================================================================
    # 4. MODAL
    # ==========================================================================
    class _HubModal(discord.ui.Modal):
        """Modal gốc: gom field + nối handler chung ``_submit``."""

        modal_key = "base"
        title_text = "Nhập liệu"

        def __init__(self) -> None:
            # Không đặt custom_id cố định: mỗi lần mở là một modal riêng, tránh đè
            # instance của người khác trong ViewStore của discord.py.
            super().__init__(title=self.title_text, timeout=180)

        async def on_submit(self, interaction: Any) -> None:  # pragma: no cover - lớp con cài đặt
            await reply_ephemeral(interaction, "⚠️ Modal chưa được nối xử lý.")

    class BioModal(_HubModal):
        modal_key = "bio"
        title_text = "Sửa Bio cá nhân"

        def __init__(self) -> None:
            super().__init__()
            self.bio_input: Any = discord.ui.TextInput(
                label="Bio của bạn",
                placeholder="Ví dụ: Tán tu Linh Lung, thích câu cá…",
                max_length=200,
                required=True,
                custom_id="linhlung:gamehub:inp:bio",
            )
            self.add_item(self.bio_input)

        async def on_submit(self, interaction: Any) -> None:
            text = str(self.bio_input.value or "").strip()
            if not text:
                await reply_ephemeral(interaction, "⚠️ Bio không được để trống.")
                return
            await run_prefix_command(interaction, f"sbio {text}", scope=SCOPE_GAME)

    class BuyModal(_HubModal):
        modal_key = "mua"
        title_text = "Mua vật phẩm"

        def __init__(self) -> None:
            super().__init__()
            self.item_input: Any = discord.ui.TextInput(
                label="Mã vật phẩm",
                placeholder="Xem mã ở nút Cửa hàng, ví dụ: can_cau",
                max_length=40,
                required=True,
                custom_id="linhlung:gamehub:inp:mua_item",
            )
            self.qty_input: Any = discord.ui.TextInput(
                label="Số lượng",
                placeholder="1",
                max_length=6,
                required=False,
                default="1",
                custom_id="linhlung:gamehub:inp:mua_qty",
            )
            self.add_item(self.item_input)
            self.add_item(self.qty_input)

        async def on_submit(self, interaction: Any) -> None:
            item = str(self.item_input.value or "").strip()
            qty = _parse_amount_token(str(self.qty_input.value or "")) or 1
            await run_prefix_command(interaction, f"smua {item} {int(qty)}", scope=SCOPE_GAME)

    class SellModal(_HubModal):
        modal_key = "ban"
        title_text = "Bán vật phẩm"

        def __init__(self) -> None:
            super().__init__()
            self.item_input: Any = discord.ui.TextInput(
                label="Mã vật phẩm (hoặc all)",
                placeholder="all",
                max_length=40,
                required=True,
                custom_id="linhlung:gamehub:inp:ban_item",
            )
            self.qty_input: Any = discord.ui.TextInput(
                label="Số lượng (bỏ trống = hết)",
                placeholder="",
                max_length=6,
                required=False,
                custom_id="linhlung:gamehub:inp:ban_qty",
            )
            self.add_item(self.item_input)
            self.add_item(self.qty_input)

        async def on_submit(self, interaction: Any) -> None:
            item = str(self.item_input.value or "").strip()
            raw_qty = str(self.qty_input.value or "").strip()
            text = f"sban {item}" + (f" {raw_qty}" if raw_qty else "")
            await run_prefix_command(interaction, text, scope=SCOPE_GAME)

    class BankAmountModal(_HubModal):
        """Gửi / rút / vay / trả nợ: một ô số tiền (chấp nhận ``all``)."""

        def __init__(self, action: str) -> None:
            self.action = action
            self.modal_key = f"bank_{action}"
            self.title_text = {
                "gui": "Gửi tiền vào ngân hàng",
                "rut": "Rút tiền từ ngân hàng",
                "vay": "Vay ngân hàng",
                "trano": "Trả nợ ngân hàng",
            }.get(action, "Ngân hàng")
            self.command = {"gui": "sgui", "rut": "srut", "vay": "svay", "trano": "strano"}.get(action, "snganhang")
            super().__init__()
            self.amount_input: Any = discord.ui.TextInput(
                label="Số Ngân phiếu (hoặc all)",
                placeholder="1000",
                max_length=12,
                required=True,
                custom_id=f"linhlung:gamehub:inp:{action}",
            )
            self.add_item(self.amount_input)

        async def on_submit(self, interaction: Any) -> None:
            raw = str(self.amount_input.value or "").strip()
            token = "all" if raw.lower() == "all" else str(_parse_amount_token(raw) or raw)
            await run_prefix_command(interaction, f"{self.command} {token}", scope=SCOPE_GAME)

    class GiftModal(_HubModal):
        modal_key = "tangxu"
        title_text = "Tặng Ngân phiếu"

        def __init__(self) -> None:
            super().__init__()
            self.user_input: Any = discord.ui.TextInput(
                label="Người nhận (mention hoặc ID)",
                placeholder="@Tên hoặc 123456789",
                max_length=60,
                required=True,
                custom_id="linhlung:gamehub:inp:tangxu_user",
            )
            self.amount_input: Any = discord.ui.TextInput(
                label="Số Ngân phiếu",
                placeholder="100",
                max_length=12,
                required=True,
                custom_id="linhlung:gamehub:inp:tangxu_amount",
            )
            self.add_item(self.user_input)
            self.add_item(self.amount_input)

        async def on_submit(self, interaction: Any) -> None:
            raw_user = str(self.user_input.value or "").strip()
            amount = _parse_amount_token(str(self.amount_input.value or ""))
            if not amount:
                await reply_ephemeral(interaction, "⚠️ Số Ngân phiếu không hợp lệ.")
                return
            member = await resolve_member(interaction, raw_user)
            if member is None:
                await reply_ephemeral(interaction, "⚠️ Không tìm thấy thành viên nhận trong bang.")
                return
            name = getattr(member, "display_name", None) or getattr(member, "name", "?")
            await run_prefix_command(
                interaction,
                f"stangxu {getattr(member, 'id', 0)} {int(amount)}",
                scope=SCOPE_GAME,
                mentions=[member],
            )
            _log.info("%s", f"[GAMEHUB] Tặng xu cho {name} ({amount})")

    class CoinFlipModal(_HubModal):
        modal_key = "tungxu"
        title_text = "Tung xu — chọn cửa"

        def __init__(self) -> None:
            super().__init__()
            self.pick: Any = discord.ui.Select(
                placeholder="Chọn Ngửa hoặc Sấp",
                min_values=1,
                max_values=1,
                options=[
                    discord.SelectOption(label="Ngửa", value="ngua", emoji="🌕"),
                    discord.SelectOption(label="Sấp", value="sap", emoji="🌑"),
                ],
                custom_id="linhlung:gamehub:sel:tungxu",
            )
            self.amount_input: Any = discord.ui.TextInput(
                label="Số Ngân phiếu cược",
                placeholder="100",
                max_length=12,
                required=True,
                custom_id="linhlung:gamehub:inp:tungxu_amount",
            )
            self.add_item(self.pick)
            self.add_item(self.amount_input)

        async def on_submit(self, interaction: Any) -> None:
            values = list(getattr(self.pick, "values", []) or [])
            pick = values[0] if values else "ngua"
            amount = _parse_amount_token(str(self.amount_input.value or ""))
            if not amount:
                await reply_ephemeral(interaction, "⚠️ Số Ngân phiếu cược không hợp lệ.")
                return
            await run_prefix_command(interaction, f"stungxu {pick} {int(amount)}", scope=SCOPE_GAME)

    class StockModal(_HubModal):
        modal_key = "chungkhoan"
        title_text = "Tra cứu cổ phiếu"

        def __init__(self) -> None:
            super().__init__()
            self.symbol_input: Any = discord.ui.TextInput(
                label="Mã cổ phiếu",
                placeholder="HYT, LINH…",
                max_length=12,
                required=True,
                custom_id="linhlung:gamehub:inp:chungkhoan",
            )
            self.add_item(self.symbol_input)

        async def on_submit(self, interaction: Any) -> None:
            symbol = str(self.symbol_input.value or "").strip().upper()
            if not symbol:
                await reply_ephemeral(interaction, "⚠️ Chưa nhập mã cổ phiếu.")
                return
            await defer_ephemeral(interaction)
            try:
                text, filename, png = await asyncio.to_thread(build_stock_payload, symbol)
            except UI_ERRORS as err:  # dịch vụ ngoài: trả lời lỗi thay vì im lặng
                _log.info("%s", f"[GAMEHUB] Lỗi cổ phiếu {symbol}: {err}")
                await reply_ephemeral(interaction, f"⚠️ Không lấy được dữ liệu cổ phiếu `{symbol}`: {err}")
                return
            file = discord.File(io.BytesIO(png), filename=filename)
            await reply_ephemeral(interaction, text, file=file)

    MODALS: dict[str, Any] = {
        "modal:bio": BioModal,
        "modal:mua": BuyModal,
        "modal:ban": SellModal,
        "modal:gui": lambda: BankAmountModal("gui"),
        "modal:rut": lambda: BankAmountModal("rut"),
        "modal:vay": lambda: BankAmountModal("vay"),
        "modal:trano": lambda: BankAmountModal("trano"),
        "modal:tangxu": GiftModal,
        "modal:tungxu": CoinFlipModal,
        "modal:chungkhoan": StockModal,
    }

    # ==========================================================================
    # 5. VIEW (BẢNG CHÍNH + BẢNG CON)
    # ==========================================================================
    class GameHubView(discord.ui.View):
        """Bảng chính ``timeout=None`` (Persistent) hoặc bảng con ephemeral."""

        def __init__(self, kind: str = "main") -> None:
            self.kind = kind if kind in BUTTONS_BY_KIND else "main"
            super().__init__(timeout=None if self.kind == "main" else SUBVIEW_TIMEOUT)
            for spec in BUTTONS_BY_KIND[self.kind]:
                self.add_item(HubButton(spec, self.kind))

        # -- điều hướng ------------------------------------------------------
        async def _open_kind(self, interaction: Any, kind: str) -> None:
            await show_ephemeral(interaction, embed=build_hub_embed(kind), view=GameHubView(kind))

        # -- hành động -------------------------------------------------------
        async def handle_action(self, interaction: Any, item: Any) -> None:
            action = str(getattr(item, "action", "") or "")
            try:
                if action == "back":
                    await self._open_kind(interaction, "main")
                    return
                if action.startswith("sub:"):
                    await self._open_kind(interaction, action.split(":", 1)[1])
                    return
                if action == "public:sanxin":
                    await run_public_sanxin(interaction)
                    return
                if action == "help":
                    await self._send_help(interaction)
                    return
                if action == "quickbet":
                    await self._open_quickbet(interaction)
                    return
                if action.startswith("minigame:"):
                    await self._open_minigame(interaction, action.split(":", 1)[1])
                    return
                if action == "job:hub":
                    await self._send_job_hub(interaction)
                    return
                if action == "job:home":
                    await self._send_job_home(interaction)
                    return
                if action in MODALS:
                    await interaction.response.send_modal(MODALS[action]())
                    return
                if action == "cmd":
                    await run_prefix_command(interaction, str(getattr(item, "command", "")), scope=SCOPE_GAME)
                    return
                await reply_ephemeral(interaction, "⚠️ Nút này chưa được nối hành động.")
            except UI_ERRORS as err:  # ranh giới UI: luôn phản hồi, không để nút "chết"
                _log.info("%s", f"[GAMEHUB] Lỗi nút {action}: {err}")
                await reply_ephemeral(interaction, f"⚠️ Có lỗi khi xử lý nút này: {err}")

        async def _send_help(self, interaction: Any) -> None:
            embed = build_help_embed()
            if embed is None:
                await reply_ephemeral(interaction, "⚠️ Thiếu thư viện discord.py.")
                return
            await reply_ephemeral(interaction, embed=embed)

        async def _send_job_hub(self, interaction: Any) -> None:
            embed = await asyncio.to_thread(build_job_listing_embed)
            if embed is None:
                await run_prefix_command(interaction, "sjob", scope=SCOPE_GAME)
                return
            from economy.job_ui import JobHubView
            view = JobHubView(getattr(interaction.user, "id", 0)) if JobHubView is not None else None
            await reply_ephemeral(interaction, embed=embed, view=view)

        async def _send_job_home(self, interaction: Any) -> None:
            uid = str(getattr(interaction.user, "id", 0))
            uname = getattr(interaction.user, "display_name", None) or getattr(interaction.user, "name", "?")
            await defer_ephemeral(interaction)
            embed, has_job = await asyncio.to_thread(build_employee_home_embed, uid, uname)
            if not has_job:
                await reply_ephemeral(
                    interaction,
                    "💼 Bạn chưa xin việc tại công ty nào. Bấm **🏢 Chọn nghề** để xem 7 tập đoàn nhé!",
                )
                return
            if isinstance(embed, str):
                await reply_ephemeral(interaction, embed)
                return
            from economy.job_ui import EmployeeHomeView

            view = EmployeeHomeView(getattr(interaction.user, "id", 0), uname)
            await reply_ephemeral(interaction, embed=embed, view=view)

        async def _open_quickbet(self, interaction: Any) -> None:
            uid = str(getattr(interaction.user, "id", 0))
            await defer_ephemeral(interaction)
            prefs = await asyncio.to_thread(get_game_prefs, uid)
            view = QuickBetConfigView(uid, prefs, save_game_prefs, _render_quick_bet_panel)
            await reply_ephemeral(interaction, _render_quick_bet_panel(prefs), view=view)

        async def _open_minigame(self, interaction: Any, game_key: str) -> None:
            if game_key == "taixiu":
                await self._open_taixiu(interaction)
                return
            if game_key not in GAME_LIMITS:
                await reply_ephemeral(interaction, "⚠️ Minigame không hợp lệ.")
                return
            await defer_ephemeral(interaction)
            # Kênh ảo riêng theo (kênh, người dùng): phiên của mỗi người không giẫm nhau.
            channel = EphemeralChannel(interaction, edit_first=False)
            await _launch_panel(channel, game_key)

        async def _open_taixiu(self, interaction: Any) -> None:
            await defer_ephemeral(interaction)
            channel = EphemeralChannel(interaction, edit_first=False)
            view = _make_taixiu_view(channel)
            if view is None:
                await reply_ephemeral(interaction, "⚠️ Thiếu thư viện discord.py nên không mở được sòng Tài Xỉu.")
                return
            round_state = _TAIXIU_ROUNDS.get(int(getattr(channel, "id", 0)))
            await channel.send(_build_taixiu_panel_text(round_state), view=view)

else:  # pragma: no cover - môi trường không có discord.py
    HubButton = None  # type: ignore[assignment,misc]
    GameHubView = None  # type: ignore[assignment,misc]
    MODALS = {}  # type: ignore[assignment,misc]
    BioModal = BuyModal = SellModal = GiftModal = CoinFlipModal = StockModal = None  # type: ignore[assignment,misc]


# ==============================================================================
# 6. ĐĂNG / LÀM MỚI / ĐĂNG KÝ PERSISTENT VIEW
# ==============================================================================
def load_game_hub_state() -> dict[str, int]:
    """Đọc ``data/gamehub_state.json``."""
    return load_panel_state(GAMEHUB_STATE_FILE)


def save_game_hub_state(channel_id: Any, message_id: Any) -> bool:
    """Ghi ``data/gamehub_state.json`` (nguyên tử)."""
    return save_panel_state(GAMEHUB_STATE_FILE, channel_id, message_id)


def register_game_hub_view(bot: Any) -> bool:
    """Đăng ký Persistent View với bot (gọi trong ``on_ready``)."""
    if discord is None or GameHubView is None:
        return False
    return register_persistent_view(bot, GameHubView("main"), label="GAMEHUB")


async def publish_game_panel(
    bot: Any,
    channel_id: int | None = None,
    rebuild: bool = False,
    *,
    fallback_channel_id: int = 0,
) -> dict[str, Any]:
    """Đăng (hoặc **edit** tin cũ) + **ghim** bảng Giải trí; mặc định kênh ``GOSSIP_CHANNEL_ID``."""
    if discord is None or GameHubView is None:
        return {"ok": False, "error": "Thiếu thư viện discord.py."}
    target = int(channel_id or GOSSIP_CHANNEL_ID or fallback_channel_id or 0)
    if target <= 0:
        return {"ok": False, "error": "Kênh Giải trí (GOSSIP_CHANNEL_ID) chưa được cấu hình."}
    return await deploy_panel(
        bot,
        embed=build_hub_embed("main"),
        view=GameHubView("main"),
        target_channel_id=target,
        state_loader=load_game_hub_state,
        state_saver=save_game_hub_state,
        rebuild=rebuild,
        pin_reason="Bảng Giải Trí Đường cố định (Persistent View)",
        label="GAMEHUB",
    )


async def ensure_game_hub_panel(bot: Any) -> dict[str, Any]:
    """Sau restart: chỉ edit tin cũ + ghim lại (không spam tin mới)."""
    try:
        return await publish_game_panel(bot, rebuild=False)
    except DISCORD_ERRORS + DISCORD_VIEW_ERRORS as err:
        _log.info("%s", f"[GAMEHUB] Bỏ qua tự đăng bảng: {err}")
        return {"ok": False, "error": str(err)}


def game_panel_status_text(result: dict[str, Any]) -> str:
    """Câu xác nhận cho ``/setup_game_panel``."""
    return panel_status_text(result, panel_name="Bảng Giải Trí Đường")


__all__ = [
    "ADMIN_COMMAND_PREFIXES",
    "BUTTONS_BY_KIND",
    "DAILY_BUTTONS",
    "ECONOMY_BUTTONS",
    "GAMEHUB_ID_PREFIX",
    "GAMEHUB_STATE_FILE",
    "GAMEHUB_TITLE",
    "GameHubView",
    "HubButtonSpec",
    "MAIN_BUTTONS",
    "MINI_BUTTONS",
    "MODAL_ACTIONS",
    "MODALS",
    "SUB_KINDS",
    "WORK_BUTTONS",
    "build_hub_embed",
    "ensure_game_hub_panel",
    "game_panel_status_text",
    "load_game_hub_state",
    "publish_game_panel",
    "register_game_hub_view",
    "save_game_hub_state",
]
