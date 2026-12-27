"""Bảng **Giải Trí Đường** — Persistent View cố định (ghim) với 4 menu chọn.

Thiết kế theo đúng quy ước của ``core/admin_panel.py``:

* ``GameHubView`` là **View cố định** (``timeout=None``), gồm đúng **4 menu**
  ``discord.ui.Select`` với ``custom_id``:
  ``linhlung:gamehub:sel:{daily,work,economy,mini}``.
* Mọi kết quả lệnh đều **ephemeral**; bấm trên bảng đã ghim không sửa tin công
  khai. Chỉ hai ngoại lệ công khai (tự xoá sau 15'): ``sanxin`` và jackpot.
* Bảng tái dùng 100% handler lệnh tiền tố cũ qua :mod:`core.hub_commands`.
* Kinh tế — cổ phiếu — việc làm (trước ở bảng Tra Cứu) nay nằm ở đây.

Module chứa cả modal nhập liệu; **không** đặt menu chọn trong Modal
(Discord chỉ cho phép TextInput ``type=4``).
"""
from __future__ import annotations

import asyncio
import io
import os
import re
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
from core.lookup_service import (
    build_help_embed,
    build_job_listing_embed,
    build_stock_payload,
    strip_vn_accents,
)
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

#: Tiền tố custom_id của bảng Giải trí.
GAMEHUB_ID_PREFIX = "linhlung:gamehub:"
GAMEHUB_TITLE = "🎮 BẢNG GIẢI TRÍ ĐƯỜNG"
GAMEHUB_STATE_FILE = os.path.join(DATA_DIR, "gamehub_state.json")
#: Thời gian sống của bảng con (tin ephemeral ~15 phút).
SUBVIEW_TIMEOUT = 900.0

SEL_DAILY_ID = GAMEHUB_ID_PREFIX + "sel:daily"
SEL_WORK_ID = GAMEHUB_ID_PREFIX + "sel:work"
SEL_ECONOMY_ID = GAMEHUB_ID_PREFIX + "sel:economy"
SEL_MINI_ID = GAMEHUB_ID_PREFIX + "sel:mini"

DAILY_PLACEHOLDER = "📅 Hằng ngày, Hồ sơ & BXH — chọn lệnh…"
WORK_PLACEHOLDER = "🎣 Lao động & Việc làm — chọn lệnh…"
ECONOMY_PLACEHOLDER = "🏦 Cửa hàng, Ngân hàng & Cổ phiếu — chọn lệnh…"
MINI_PLACEHOLDER = "🎲 Minigame & Trợ giúp — chọn trò chơi…"


# ==============================================================================
# 1. KHAI BÁO MENU (dữ liệu thuần, test được không cần discord)
# ==============================================================================
@dataclass(frozen=True)
class HubOptionSpec:
    """Một dòng trong menu chọn: nhãn, hành động và lệnh tiền tố tương ứng."""

    key: str
    label: str
    emoji: str
    description: str
    action: str
    command: str = ""


DAILY_OPTIONS: tuple[HubOptionSpec, ...] = (
    HubOptionSpec("sdiemdanh", "Điểm danh", "📅", "Điểm danh hằng ngày", "cmd", "sdiemdanh"),
    HubOptionSpec("svi", "Ví", "💰", "Xem ví Ngân phiếu", "cmd", "svi"),
    HubOptionSpec("snv", "Nhiệm vụ", "📜", "Nhiệm vụ hằng ngày", "cmd", "snv"),
    HubOptionSpec("stui", "Túi đồ", "🎒", "Xem túi đồ", "cmd", "stui"),
    HubOptionSpec("sstreak", "Chuỗi", "🔥", "Chuỗi điểm danh", "cmd", "sstreak"),
    HubOptionSpec("sticket", "Vé", "🎟️", "Vé & lượt chơi", "cmd", "sticket"),
    HubOptionSpec("sls", "Lịch sử", "🧾", "Lịch sử giao dịch", "cmd", "sls"),
    HubOptionSpec("spc", "Cấp PC", "🖥️", "Cấp PC / danh hiệu", "cmd", "spc"),
    HubOptionSpec("scap", "Cấp độ", "📈", "Cấp độ hiện tại", "cmd", "scap"),
    HubOptionSpec("stanthu", "Tân thủ", "🎁", "Quà tân thủ", "cmd", "stanthu"),
    HubOptionSpec("modal:bio", "Sửa Bio", "✏️", "Cập nhật bio cá nhân", "modal:bio"),
    HubOptionSpec("public:sanxin", "Xin xu", "🥣", "Xin xu (đăng công khai)", "public:sanxin", "sanxin"),
    HubOptionSpec("sbxhxu", "BXH Xu", "🏆", "Bảng xếp hạng Ngân phiếu", "cmd", "sbxhxu"),
    HubOptionSpec("sbxhfish", "BXH Cá", "🐟", "Bảng xếp hạng câu cá", "cmd", "sbxhfish"),
)

WORK_OPTIONS: tuple[HubOptionSpec, ...] = (
    HubOptionSpec("scauca", "Câu cá", "🎣", "Câu cá kiếm Ngân phiếu", "cmd", "scauca"),
    HubOptionSpec("sdaomo", "Đào mỏ", "⛏️", "Đào quặng", "cmd", "sdaomo"),
    HubOptionSpec("ssanthu", "Săn thú", "🐺", "Săn thú rừng", "cmd", "ssanthu"),
    HubOptionSpec("schatcay", "Chặt cây", "🌳", "Chặt gỗ", "cmd", "schatcay"),
    HubOptionSpec("sluyenkim", "Luyện kim", "🔥", "Luyện kim", "cmd", "sluyenkim"),
    HubOptionSpec("scd", "Giãn cách", "⏱️", "Kiểm tra giãn cách", "cmd", "scd"),
    HubOptionSpec("sbosuutam", "Bộ sưu tầm", "🧩", "Bộ sưu tầm", "cmd", "sbosuutam"),
    HubOptionSpec("stkcauca", "Thống kê cá", "📊", "Thống kê câu cá", "cmd", "stkcauca"),
    HubOptionSpec("job:home", "Việc làm", "💼", "Trang nhân viên của bạn", "job:home"),
    HubOptionSpec("job:hub", "Chọn nghề", "🏢", "7 tập đoàn & việc làm", "job:hub"),
    HubOptionSpec("sbanca", "Bán cá", "🐟", "Bán cá", "cmd", "sbanca"),
    HubOptionSpec("sbanmo", "Bán quặng", "🪨", "Bán quặng", "cmd", "sbanmo"),
    HubOptionSpec("sbanthu", "Bán thú", "🦴", "Bán thú", "cmd", "sbanthu"),
    HubOptionSpec("sbango", "Bán gỗ", "🪵", "Bán gỗ", "cmd", "sbango"),
)

ECONOMY_OPTIONS: tuple[HubOptionSpec, ...] = (
    HubOptionSpec("scuahang", "Cửa hàng", "🏪", "Cửa hàng vật phẩm", "cmd", "scuahang"),
    HubOptionSpec("modal:mua", "Mua", "🛒", "Mua vật phẩm", "modal:mua"),
    HubOptionSpec("modal:ban", "Bán", "💸", "Bán vật phẩm", "modal:ban"),
    HubOptionSpec("stui", "Túi đồ", "🎒", "Xem túi đồ", "cmd", "stui"),
    HubOptionSpec("snganhang", "Ngân hàng", "🏦", "Xem ngân hàng", "cmd", "snganhang"),
    HubOptionSpec("smotk", "Mở TK", "🧾", "Mở tài khoản tiết kiệm", "cmd", "smotk"),
    HubOptionSpec("modal:gui", "Gửi tiền", "📥", "Gửi tiền vào ngân hàng", "modal:gui"),
    HubOptionSpec("modal:rut", "Rút tiền", "📤", "Rút tiền khỏi ngân hàng", "modal:rut"),
    HubOptionSpec("modal:vay", "Vay", "🤝", "Vay ngân hàng", "modal:vay"),
    HubOptionSpec("modal:trano", "Trả nợ", "💳", "Trả nợ ngân hàng", "modal:trano"),
    HubOptionSpec("modal:tangxu", "Tặng xu", "🎁", "Tặng Ngân phiếu", "modal:tangxu"),
    HubOptionSpec("modal:chungkhoan", "Cổ phiếu", "📈", "Xem giá & biểu đồ cổ phiếu", "modal:chungkhoan"),
)

MINI_OPTIONS: tuple[HubOptionSpec, ...] = (
    HubOptionSpec("minigame:taixiu", "Tài Xỉu", "🎲", "Sòng Tài Xỉu", "minigame:taixiu"),
    HubOptionSpec("minigame:baucua", "Bầu Cua", "🦀", "Bầu Cua", "minigame:baucua"),
    HubOptionSpec("minigame:giaothong", "Đèn GT", "🚦", "Đèn giao thông", "minigame:giaothong"),
    HubOptionSpec("minigame:caothap", "Cao Thấp", "🃏", "Cao Thấp", "minigame:caothap"),
    HubOptionSpec("modal:tungxu", "Tung xu", "🪙", "Tung xu Ngửa/Sấp", "modal:tungxu"),
    HubOptionSpec("quickbet", "Cược nhanh", "⚡", "Cấu hình cược nhanh", "quickbet"),
    HubOptionSpec("help", "Trợ giúp", "❓", "Danh sách lệnh & cách dùng", "help"),
)

OPTIONS_BY_ID: dict[str, tuple[HubOptionSpec, ...]] = {
    SEL_DAILY_ID: DAILY_OPTIONS,
    SEL_WORK_ID: WORK_OPTIONS,
    SEL_ECONOMY_ID: ECONOMY_OPTIONS,
    SEL_MINI_ID: MINI_OPTIONS,
}

#: Mô tả ngắn 4 nhóm (dùng cho embed).
SUB_KINDS: dict[str, str] = {
    "daily": "📅 Hằng ngày — điểm danh, ví, nhiệm vụ, chuỗi, vé, lịch sử, PC, cấp, tân thủ, bio, xin xu, BXH…",
    "work": "🎣 Lao động — câu cá, đào mỏ, săn thú, chặt cây, luyện kim, việc làm, bán tài nguyên…",
    "economy": "🏦 Kinh tế — cửa hàng, ngân hàng, gửi/rút/vay/trả nợ, tặng xu, cổ phiếu…",
    "mini": "🎲 Minigame — Tài Xỉu, Bầu Cua, Đèn Giao Thông, Cao Thấp, tung xu, cược nhanh…",
}

#: Hành động cần mở Modal.
MODAL_ACTIONS: frozenset[str] = frozenset(
    spec.action
    for specs in OPTIONS_BY_ID.values()
    for spec in specs
    if spec.action.startswith("modal:")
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
    """Embed bảng chính (4 menu) — ``kind`` giữ tương thích các lời gọi cũ."""
    if discord is None:  # pragma: no cover
        return None
    desc = (
        "Bảng **cố định** tại kênh này. Chọn một mục trong **4 menu bên dưới** — "
        "kết quả trả **ẩn (ephemeral)** ngay tại chỗ, không trôi kênh.\n\n"
        f"{SUB_KINDS['daily']}\n"
        f"{SUB_KINDS['work']}\n"
        f"{SUB_KINDS['economy']}\n"
        f"{SUB_KINDS['mini']}\n\n"
        "💡 **BXH Xu**, **Cổ phiếu**, **Việc làm** đã chuyển từ bảng Tra Cứu sang đây.\n"
        "⚠️ Chỉ hai ngoại lệ được đăng **công khai** (tự xoá sau 15 phút): **Xin xu** "
        "và thông báo **jackpot** khi có người thắng lớn.\n"
    )
    embed = discord.Embed(title=GAMEHUB_TITLE, description=desc[:4000], color=0x0F766E)
    embed.set_footer(text="Linh Lung Game Hub · Persistent View · /setup_game_panel để làm mới")
    return embed


# ==============================================================================
# 3. VIEW + MENU CHỌN
# ==============================================================================
if discord is not None:

    def _select_options(specs: tuple[HubOptionSpec, ...]) -> list[Any]:
        return [
            discord.SelectOption(
                label=spec.label[:100],
                value=spec.key[:100],
                description=spec.description[:100] or None,
                emoji=spec.emoji or None,
            )
            for spec in specs[:25]
        ]

    class _GameHubSelect(discord.ui.Select):
        """Menu chọn dùng chung: tra spec theo ``value`` rồi nhờ View định tuyến."""

        def __init__(
            self,
            specs: tuple[HubOptionSpec, ...],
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

    class DailySelect(_GameHubSelect):
        def __init__(self) -> None:
            super().__init__(DAILY_OPTIONS, custom_id=SEL_DAILY_ID, placeholder=DAILY_PLACEHOLDER, row=0)

    class WorkSelect(_GameHubSelect):
        def __init__(self) -> None:
            super().__init__(WORK_OPTIONS, custom_id=SEL_WORK_ID, placeholder=WORK_PLACEHOLDER, row=1)

    class EconomySelect(_GameHubSelect):
        def __init__(self) -> None:
            super().__init__(ECONOMY_OPTIONS, custom_id=SEL_ECONOMY_ID, placeholder=ECONOMY_PLACEHOLDER, row=2)

    class MiniSelect(_GameHubSelect):
        def __init__(self) -> None:
            super().__init__(MINI_OPTIONS, custom_id=SEL_MINI_ID, placeholder=MINI_PLACEHOLDER, row=3)

    # ==========================================================================
    # 4. MODAL (chỉ TextInput — Discord không cho Select trong Modal)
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
                placeholder="Xem mã ở bảng giá Cửa hàng, vd: can_sat",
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
        """Tung xu — **TextInput** thay cho menu (Modal chỉ nhận TextInput)."""

        modal_key = "tungxu"
        title_text = "Tung xu — chọn cửa"

        def __init__(self) -> None:
            super().__init__()
            self.pick_input: Any = discord.ui.TextInput(
                label="Cửa",
                placeholder="Ngửa hoặc Sấp",
                max_length=20,
                required=True,
                custom_id="linhlung:gamehub:inp:tungxu_pick",
            )
            self.amount_input: Any = discord.ui.TextInput(
                label="Số Ngân phiếu cược",
                placeholder="100",
                max_length=12,
                required=True,
                custom_id="linhlung:gamehub:inp:tungxu_amount",
            )
            self.add_item(self.pick_input)
            self.add_item(self.amount_input)

        async def on_submit(self, interaction: Any) -> None:
            pick = parse_coin_side(self.pick_input.value)
            if not pick:
                await reply_ephemeral(interaction, "⚠️ Chỉ nhận **Ngửa** hoặc **Sấp** (không phân biệt hoa thường/dấu).")
                return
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
    # 5. VIEW
    # ==========================================================================
    class ShopActionView(discord.ui.View):
        """Nút thao tác nhanh ngay dưới bảng giá Cửa hàng."""
        def __init__(self) -> None:
            super().__init__(timeout=SUBVIEW_TIMEOUT)
        @discord.ui.button(label="Mua vật phẩm", emoji="🛒", style=discord.ButtonStyle.success, row=0)
        async def buy_btn(self, interaction: Any, _button: Any) -> None:
            await interaction.response.send_modal(BuyModal())
        @discord.ui.button(label="Bán vật phẩm", emoji="💸", style=discord.ButtonStyle.danger, row=0)
        async def sell_btn(self, interaction: Any, _button: Any) -> None:
            await interaction.response.send_modal(SellModal())
        @discord.ui.button(label="Túi đồ", emoji="🎒", style=discord.ButtonStyle.secondary, row=0)
        async def bag_btn(self, interaction: Any, _button: Any) -> None:
            await run_prefix_command(interaction, "stui", scope=SCOPE_GAME)
    class GameHubView(discord.ui.View):
        """Bảng chính Persistent (``timeout=None``) với 4 menu chọn."""

        def __init__(self, kind: str = "main", *, ephemeral: bool = False) -> None:
            self.kind = kind or "main"
            super().__init__(timeout=SUBVIEW_TIMEOUT if ephemeral else None)
            self.add_item(DailySelect())
            self.add_item(WorkSelect())
            self.add_item(EconomySelect())
            self.add_item(MiniSelect())

        async def handle_action(self, interaction: Any, spec: HubOptionSpec) -> None:
            action = str(getattr(spec, "action", "") or "")
            try:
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
                    cmd_name = str(getattr(spec, "command", ""))
                    await run_prefix_command(interaction, cmd_name, scope=SCOPE_GAME)
                    if cmd_name == "scuahang":
                        await reply_ephemeral(interaction, "🛒 **Thao tác nhanh tại Cửa hàng:**", view=ShopActionView())
                    return
                await reply_ephemeral(interaction, "⚠️ Mục này chưa được nối hành động.")
            except UI_ERRORS as err:  # ranh giới UI: luôn phản hồi, không để menu "chết"
                _log.info("%s", f"[GAMEHUB] Lỗi mục {action}: {err}")
                await reply_ephemeral(interaction, f"⚠️ Có lỗi khi xử lý mục này: {err}")

        async def _send_help(self, interaction: Any) -> None:
            embed = build_help_embed()
            if embed is None:
                await reply_ephemeral(interaction, "⚠️ Thiếu thư viện discord.py.")
                return
            await reply_ephemeral(interaction, embed=embed)

        async def _send_job_hub(self, interaction: Any) -> None:
            await defer_ephemeral(interaction)
            embed = await asyncio.to_thread(build_job_listing_embed)
            if embed is None:
                await run_prefix_command(interaction, "sjob", scope=SCOPE_GAME)
                return
            from economy import job_ui as _job_ui

            job_view_cls: Any = getattr(_job_ui, "JobHubView", None)
            view = job_view_cls(getattr(interaction.user, "id", 0)) if job_view_cls is not None else None
            await reply_ephemeral(interaction, embed=embed, view=view)

        async def _send_job_home(self, interaction: Any) -> None:
            uid = str(getattr(interaction.user, "id", 0))
            uname = str(getattr(interaction.user, "display_name", None) or getattr(interaction.user, "name", None) or "?")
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

            view = EmployeeHomeView(getattr(interaction.user, "id", 0), uname) if EmployeeHomeView is not None else None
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
    GameHubView = None  # type: ignore[assignment,misc]
    MODALS = {}  # type: ignore[assignment,misc]
    BioModal = BuyModal = SellModal = GiftModal = CoinFlipModal = StockModal = None  # type: ignore[assignment,misc]
    DailySelect = WorkSelect = EconomySelect = MiniSelect = None  # type: ignore[assignment,misc]


# ==============================================================================
# 6. TIỆN ÍCH THUẦN (test được)
# ==============================================================================
def parse_coin_side(raw: Any) -> str:
    """Chuẩn hoá lựa chọn tung xu: trả ``"ngua"``, ``"sap"`` hoặc ``""``.

    Không phân biệt hoa thường/dấu; chấp nhận cả ``heads``/``tails``.
    """
    token = re.sub(r"\s+", " ", strip_vn_accents(raw)).strip()
    token = token.removeprefix("mat ").strip()
    if token in {"ngua", "ngu", "head", "heads", "h"}:
        return "ngua"
    if token in {"sap", "tail", "tails", "t"}:
        return "sap"
    return ""


# ==============================================================================
# 7. ĐĂNG / LÀM MỚI / ĐĂNG KÝ PERSISTENT VIEW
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
    "DAILY_OPTIONS",
    "DAILY_PLACEHOLDER",
    "ECONOMY_OPTIONS",
    "ECONOMY_PLACEHOLDER",
    "GAMEHUB_ID_PREFIX",
    "GAMEHUB_STATE_FILE",
    "GAMEHUB_TITLE",
    "GameHubView",
    "HubOptionSpec",
    "MINI_OPTIONS",
    "MINI_PLACEHOLDER",
    "MODALS",
    "MODAL_ACTIONS",
    "OPTIONS_BY_ID",
    "SEL_DAILY_ID",
    "SEL_ECONOMY_ID",
    "SEL_MINI_ID",
    "SEL_WORK_ID",
    "SUBVIEW_TIMEOUT",
    "SUB_KINDS",
    "WORK_OPTIONS",
    "WORK_PLACEHOLDER",
    "build_hub_embed",
    "ensure_game_hub_panel",
    "game_panel_status_text",
    "load_game_hub_state",
    "parse_coin_side",
    "publish_game_panel",
    "register_game_hub_view",
    "save_game_hub_state",
]
