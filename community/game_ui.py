"""Giao diện Discord UI nâng cấp cho hệ thống trò chơi Giải Trí Đường.

Tham khảo thiết kế từ ảnh mẫu:
- Bảng điều khiển Tài Xỉu tương tác (Tài/Xỉu/Chẵn/Lẻ + Tổng điểm 3..18 + Đặt Cược Nhanh)
- Bảng cấu hình Đặt Cược Nhanh (ephemeral, 5 nút lối tắt, Modal sửa lối tắt, bật/tắt game)
- Menu hướng dẫn Dropdown 6 danh mục + nút FAQ
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable

from shared.currency import MAX_TOKEN_AMOUNT

try:
    import discord
except ImportError:
    discord = None


def _fmt_short_amount(val: int) -> str:
    v = int(val)
    if v >= 1_000_000 and v % 1_000_000 == 0:
        return f"{v // 1_000_000}M"
    if v >= 1_000 and v % 1_000 == 0:
        return f"{v // 1_000}k"
    return f"{v:,}"


def _parse_amount_token(raw: str) -> int | None:
    s = (raw or "").strip().lower().replace(",", "").replace(".", "").replace(" ", "")
    if not s:
        return None
    mult = 1
    if s.endswith("k"):
        mult = 1_000
        s = s[:-1]
    elif s.endswith("m"):
        mult = 1_000_000
        s = s[:-1]
    if not s.isdigit():
        return None
    val = int(s) * mult
    return val if 0 < val <= MAX_TOKEN_AMOUNT else None


HELP_CATEGORIES: list[dict[str, Any]] = [
    {
        "value": "economy",
        "label": "Kinh tế & Cá nhân",
        "emoji": "💰",
        "desc": "Quản lý tài sản, giao dịch và thông tin cá nhân.",
        "title": "💰 Kinh tế & Cá nhân",
        "body": (
            "• `stanthu`, `sstart`, `sgs`: Nhận quà Event đăng nhập lần đầu (**+10.000 Ngân phiếu**, 1 lần/người)\n"
            "• `sdiemdanh`, `sdaily`: Điểm danh nhận Ngân phiếu hằng ngày (tự động nhận Event 10k nếu lần đầu)\n"
            "• `svi`, `sxu`, `sbal`, `sbalance`: Xem số dư ví Ngân phiếu, chuỗi điểm danh & cấp độ\n"
            "• `sstreak`: Xem chuỗi điểm danh liên tiếp\n"
            "• `sticket`: Xem số lượng Xu sự kiện đang sở hữu\n"
            "• `sanxin`: Kêu gọi quyên góp Ngân phiếu (có nút tặng nhanh 10/50/100 Ngân phiếu)\n"
            "• `stangxu @tên <số>`, `sgive @tên <số>`: Tặng Ngân phiếu trực tiếp cho thành viên khác\n"
            "• `smotk`, `smotaikhoan`: Mở tài khoản ngân hàng miễn phí\n"
            "• `snganhang`, `sbank`: Xem sổ tiết kiệm, lãi kép (+2%/ngày) & dư nợ vay\n"
            "• `sgui <số|all>`, `srut <số|all>`: Gửi / rút tiền ngân hàng\n"
            "• `svay <số>`, `strano <số|all>`: Vay vốn (tối đa 1.000 Ngân phiếu, lãi 5%/ngày) & trả nợ\n"
            "• `sls`: Xem 10 giao dịch gần nhất của bạn\n"
            "• `snv`, `squest`: Xem & nhận thưởng nhiệm vụ ngày (+150 Ngân phiếu & +1 Xu)\n"
            "• `sme`: Xem ví **đa tiền tệ** (Ngân phiếu, Xu, Văn ngọc nạp, Văn ngọc khóa, Văn ngọc mây, Cá, Danh hiệu)\n"
            "• `sdve [số]`: Đổi Xu sang Ngân phiếu ngẫu nhiên (100–1.000 Ngân phiếu/vé)\n"
            "• `schuyen @tên <số> <np|xu|vnk|vnm|vnn>`: Chuyển đa tiền tệ\n"
            "• `sjob`, `sjoblist`: Trung tâm việc làm **7 công ty** (5 bước tương tác) • `sxinviec <MÃ>`, `swork`, `snghiviec`\n"
            "• `sjobinfo`, `strangchu`: **Trang Chủ Nhân Viên** (3 nút: Rút Lương / Nghỉ Việc / Tải Lại) • `srutluong`: Rút lương Văn ngọc khóa\n"
            "• Việc từng công ty (CD 1p): `sjobdaomo` (VAPH), `sjobsushi` (SUSI), `sjobnext` (NEXT), `sjobecos` (ECOS), `sjoblogx` (LOGX), `sjobmedx` (MEDX), `sjobwood` (WOOD)\n"
            "• `scp`, `scophieu`: Sàn chứng khoán **21 mã** (biểu đồ **Giờ/Ngày/Tháng/Năm**, thuế **10%**, trần **5%**)\n"
            "• `smuacp <MÃ> <SL>`, `sbancp <MÃ> <SL>`, `sdanhmuc`: Mua/bán & xem danh mục cổ phiếu"
        ),
    },
    {
        "value": "games",
        "label": "Trò chơi & Giải trí",
        "emoji": "🎮",
        "desc": "Các mini-game giải trí, cược Ngân phiếu và thử vận may.",
        "title": "🎮 Trò chơi & Giải trí",
        "body": (
            "• `staixiu`: Mở bảng **Tài Xỉu tương tác** (đếm ngược 30s, giãn cách 15s, cược tối đa 500.000 Ngân phiếu)\n"
            "• `staixiu <tai|xiu|chan|le|3..18> <số>`: Đặt cược nhanh bằng lệnh\n"
            "• **Tỉ lệ trả thưởng Tài Xỉu:**\n"
            "  - Tài (11–18), Xỉu (3–10), Chẵn, Lẻ: **x2**\n"
            "  - Tổng điểm chính xác: `10,11: x6` • `9,12: x7` • `8,13: x8` • `7,14: x12` • `6,15: x15` • `5,16: x20` • `4,17: x50` • `3,18: x150`\n"
            "• **Đặt Cược Nhanh:** Bấm nút `⚡ Đặt Cược Nhanh` trên bảng Tài Xỉu để tùy chỉnh 5 mức cược lối tắt & bật/tắt game\n"
            "• `stungxu <ngua|sap> <số>`: Tung đồng xu 50/50 nhân đôi tiền cược\n"
            "• `sid <mã>`: Xem chi tiết một phiên Tài Xỉu đã xổ\n"
            "• `sbc`: Mở bảng **Bầu Cua** 30s (nút bấm + Đặt Cược Nhanh, tối đa 500k)\n"            "• `sgt`: Mở bảng **Đèn Giao Thông** 30s (Xanh x1.9, Vàng x3.2, Đỏ x6.5, Nổ x15)\n"
            "• `scf <h|t> <số>`: Tung đồng xu • `sdice <1-6> <số>`: Xúc xắc (x6)\n"
            "• `sct`: Mở bảng **Cao Thấp** bài A–K 30s (tối đa 1k) • `sdoanso <1-20>`: Đoán số\n"
            "• `svq [np|vnk]`: Vòng quay may mắn (500 Ngân phiếu hoặc 10 Văn ngọc khóa)\n"
            "• `slixi <tổng> [suất]`, `snhanlixi <mã>`: Phát & nhận lì xì kênh"
        ),
    },
    {
        "value": "gathering",
        "label": "Câu cá, Đào mỏ, Săn thú & Chặt cây",
        "emoji": "⛏️",
        "desc": "Hoạt động kiếm tài nguyên, nguyên liệu và luyện kim.",
        "title": "⛏️ Câu cá, Đào mỏ, Săn thú & Chặt cây",
        "body": (
            "• `scauca`, `sfish`: Câu cá kiếm Ngân phiếu (hồi **5 phút**, có tỉ lệ ra 🗑️ rác 0 Ngân phiếu & cá hiếm vào BST)\n"
            "• `sbanca [mã|all]`: Bán nhanh toàn bộ cá trong túi\n"
            "• `stkcauca`: Xem thống kê số lượt câu cá của bạn\n"
            "• `sdaomo`, `smine`: Đào mỏ kiếm quặng, cổ vật & Linh Thạch (hồi **7 phút**, có tỉ lệ 🗑️ rác 0 Ngân phiếu)\n"
            "• `sore`, `smo`, `squang`: Xem các loại quặng & thỏi đang có trong túi\n"
            "• `sluyenkim <sat|bac|vang>`: Luyện 2 quặng thô thành 1 thỏi kim loại giá cao hơn\n"
            "• `sbanmo [mã|all]`: Bán nhanh quặng & thỏi trong túi\n"
            "• `ssanthu`: Săn thú rừng (hồi **4 phút**, cần mua kiếm từ `svukhi`)\n"
            "• `svukhi`: Xem danh sách kiếm săn thú • `sthu`: Xem thú săn trong túi • `sbanthu`: Bán nhanh thú\n"
            "• `schatcay`: Chặt cây lấy gỗ quý (hồi **8 phút**, có tỉ lệ gặp 🐦 chim, 🦊 thú, 🐝 ong, 🌸 lan vào BST)\n"
            "• `sriu`: Xem danh sách rìu • `sgo`: Xem gỗ trong túi • `sbango`: Bán nhanh gỗ\n"
            "• `sbosuutam [ca|mo|rung]`, `sbst`, `ssuutam`, `strungbay`: Mở Bộ Sưu Tập Trưng Bày"
        ),
    },
    {
        "value": "items",
        "label": "Vật phẩm & Thú cưng",
        "emoji": "🎒",
        "desc": "Quản lý kho đồ, thú cưng và cửa hàng.",
        "title": "🎒 Vật phẩm & Thú cưng",
        "body": (
            "• `scuahang`, `sshop`: Xem cửa hàng công cụ, vũ khí, rìu, thú cưng & bảng thu mua\n"
            "• `smua <mã> [số_lượng]`, `sbuy`: Mua vật phẩm trong cửa hàng\n"
            "• `stui`, `skho`, `sinv`: Xem toàn bộ túi đồ của bạn\n"
            "• `sbosuutam [ca|mo|rung] [@người]`, `sbst`, `ssuutam`, `strungbay`: Xem **🏛️ Bộ Sưu Tập Trưng Bày** (lưu vĩnh viễn)\n"
            "• `sban <mã|all> [số_lượng]`, `ssell`: Bán cá, quặng, thỏi, thú hoặc gỗ lấy Ngân phiếu\n"
            "• `spet`: Xem danh sách thú cưng đang sở hữu & hướng dẫn nhận nuôi\n"
            "• `sitem`: Xem nhanh danh mục vật phẩm hiếm & công thức luyện kim"
        ),
    },
    {
        "value": "ranking",
        "label": "Xếp hạng & Thi đấu",
        "emoji": "🏆",
        "desc": "Xem bảng xếp hạng, thứ hạng cá nhân và cấp độ.",
        "title": "🏆 Xếp hạng & Thi đấu",
        "body": (
            "• `sbxh`, `sbxhxu`, `stopxu`: Bảng xếp hạng Phú Hộ (nhiều Ngân phiếu nhất)\n"
            "• `sbxhfish`: Bảng xếp hạng cần thủ (số lượt câu cá)\n"
            "• `sbxhstreak`: Bảng xếp hạng chuỗi điểm danh dài nhất\n"
            "• `sbxhsanthu`: Bảng xếp hạng thợ săn (số lượt săn thú)\n"
            "• `sbxhcc`: Bảng xếp hạng tiều phu (số lượt chặt cây)\n"
            "• `sbxhticket`, `sbxhkct`, `sbxhorbs`, `sbxhruby`, `sbxhcp`: BXH Xu, Văn ngọc nạp, Văn ngọc khóa, Văn ngọc mây & Cổ đông\n"
            "• `splace`: Xem thứ hạng hiện tại của bạn trên các bảng xếp hạng\n"
            "• `scap`, `slevel`, `srank`: Xem cấp độ & bậc Đài Vinh Danh"
        ),
    },
    {
        "value": "utility",
        "label": "Tiện ích & Hệ thống",
        "emoji": "⚙️",
        "desc": "Thẻ hồ sơ, thời gian hồi, cài đặt nhanh và công cụ.",
        "title": "⚙️ Tiện ích & Hệ thống",
        "body": (
            "• `spc`, `sstats`, `stk`: Xem thẻ hồ sơ cá nhân (Ngân phiếu, ngân hàng, thú cưng, thống kê W/L, bio)\n"
            "• `sbio <nội_dung>`: Cập nhật giới thiệu cá nhân • `sprovince <tỉnh>`: Tỉnh/thành đại diện\n"
            "• `sdh`, `sdanhhieu [mã|off]`: Xem, mua & trang bị danh hiệu\n"
            "• `scd`: Kiểm tra thời gian hồi (cooldown) của câu cá, đào mỏ, săn thú, chặt cây & điểm danh\n"
            "• `sid <mã_phiên>`: Tra cứu kết quả chi tiết một phiên Tài Xỉu\n"
            "• `shelp`, `smenu`, `sgame`, `strogiup`: Mở menu hướng dẫn tương tác này"
        ),
    },
]

FAQ_TEXT = (
    "❓ **CÂU HỎI THƯỜNG GẶP (FAQ)**\n"
    "1. **Tại sao lệnh bắt đầu bằng chữ `s`?** — Toàn bộ lệnh kinh tế dùng tiền tố `s` hoặc `S` (không có dấu gạch dưới `_`) để dễ gõ trên điện thoại.\n"
    "2. **Làm sao chơi Tài Xỉu nhanh?** — Gõ `staixiu` rồi bấm nút `⚡ Đặt Cược Nhanh` để đặt 5 mức cược lối tắt.\n"
    "3. **Tại sao không săn thú được?** — Bạn cần mua ít nhất một thanh kiếm (`smua kiem_go`, xem mã bằng `svukhi`).\n"
    "4. **Luyện kim có lợi gì?** — `sluyenkim` ghép 2 quặng thô thành 1 thỏi có giá bán cao hơn tổng 2 quặng lẻ.\n"
    "5. **Tiền trong ngân hàng có an toàn không?** — Có! Gửi tiết kiệm hưởng lãi kép **+2%/ngày** và không bị mất khi chơi mini-game.\n"
    "6. **Sàn chứng khoán & Xin việc hoạt động sao?** — `scp` có 21 mã, biểu đồ 4 khung (Giờ/Ngày/Tháng/Năm), thuế 10% & trần sở hữu 5%. `sjob` gồm 7 công ty với phí đơn, thử việc, hồi ca & hợp đồng riêng."
)


def build_help_embed(category_value: str | None = None):
    if discord is None:
        return None
    if category_value:
        cat = next((c for c in HELP_CATEGORIES if c["value"] == category_value), HELP_CATEGORIES[0])
        embed = discord.Embed(
            title=cat["title"],
            description=cat["body"],
            color=0x0F766E,
        )
        embed.set_footer(text=f"Danh mục: {cat['label']} • Tiền tố lệnh: s hoặc S (không dùng dấu _)")
        return embed

    embed = discord.Embed(
        title="🎮 TRUNG TÂM HƯỚNG DẪN — GIẢI TRÍ ĐƯỜNG",
        description=(
            "Chào mừng bạn đến với hệ thống mini-game & kinh tế của **Linh Lung Bot**!\n"
            "Chọn một danh mục ở menu bên dưới để xem chi tiết từng lệnh (tiền tố `s` hoặc `S`)."
        ),
        color=0x0F766E,
    )
    for cat in HELP_CATEGORIES:
        embed.add_field(
            name=f"{cat['emoji']} {cat['label']}",
            value=cat["desc"],
            inline=True,
        )
    embed.set_footer(text="Mẹo: Gõ staixiu mở bảng cược • sbosuutam xem trưng bày • scd kiểm tra hồi chiêu")
    return embed


if discord is not None and hasattr(discord, "ui") and hasattr(discord.ui, "Modal") and hasattr(discord.ui, "Select"):
    class HelpCategorySelect(discord.ui.Select):
        def __init__(self):
            options = [
                discord.SelectOption(
                    label=c["label"],
                    value=c["value"],
                    description=c["desc"][:100],
                    emoji=c["emoji"],
                )
                for c in HELP_CATEGORIES
            ]
            super().__init__(
                placeholder="Chọn danh mục lệnh cần xem...",
                min_values=1,
                max_values=1,
                options=options,
                row=0,
            )

        async def callback(self, interaction: discord.Interaction):
            chosen = self.values[0]
            await interaction.response.edit_message(embed=build_help_embed(chosen), view=self.view)


    class HelpFAQButton(discord.ui.Button):
        def __init__(self):
            super().__init__(
                label="Câu hỏi thường gặp (FAQ)...",
                emoji="❓",
                style=discord.ButtonStyle.secondary,
                row=1,
            )

        async def callback(self, interaction: discord.Interaction):
            await interaction.response.send_message(FAQ_TEXT, ephemeral=True)


    class HelpMenuView(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=300)
            self.add_item(HelpCategorySelect())
            self.add_item(HelpFAQButton())


    class QuickBetEditModal(discord.ui.Modal, title="Sửa Lối Tắt Đặt Cược Nhanh"):
        presets_input = discord.ui.TextInput(
            label="5 mức cược (cách nhau dấu phẩy)",
            placeholder="Ví dụ: 50, 100, 250, 500, 1000 hoặc 10k, 50k, 100k, 250k, 500k",
            required=True,
            max_length=100,
        )
        default_input = discord.ui.TextInput(
            label="Mức cược nhanh mặc định",
            placeholder="Ví dụ: 100 hoặc 10k",
            required=False,
            max_length=20,
        )

        def __init__(
            self,
            uid: str,
            current_presets: list[int],
            current_default: int,
            save_prefs_fn: Callable[..., dict[str, Any]],
            render_fn: Callable[[dict[str, Any]], str],
            parent_view: "QuickBetConfigView",
        ):
            super().__init__()
            self.uid = uid
            self.save_prefs_fn = save_prefs_fn
            self.render_fn = render_fn
            self.parent_view = parent_view
            self.presets_input.default = ", ".join(_fmt_short_amount(x) for x in current_presets)
            self.default_input.default = _fmt_short_amount(current_default)

        async def on_submit(self, interaction: discord.Interaction):
            raw_tokens = [t.strip() for t in self.presets_input.value.split(",") if t.strip()]
            parsed = []
            for tok in raw_tokens:
                val = _parse_amount_token(tok)
                if val is not None:
                    parsed.append(min(500_000, max(1, val)))
            if len(parsed) < 1:
                await interaction.response.send_message("⚠️ Không đọc được mức cược nào hợp lệ! Ví dụ đúng: `50, 100, 250, 500, 1000`.", ephemeral=True)
                return
            while len(parsed) < 5:
                parsed.append(parsed[-1])
            parsed = parsed[:5]
            default_val = _parse_amount_token(self.default_input.value) if self.default_input.value.strip() else parsed[0]
            if default_val is None:
                default_val = parsed[0]
            default_val = min(500_000, max(1, default_val))

            prefs = await asyncio.to_thread(
                self.save_prefs_fn,
                self.uid,
                quick_bet_amount=default_val,
                presets=parsed,
            )
            self.parent_view.rebuild(prefs)
            await interaction.response.edit_message(content=self.render_fn(prefs), view=self.parent_view)


    class QuickBetPresetButton(discord.ui.Button):
        def __init__(self, amount: int, is_active: bool, row: int = 0):
            super().__init__(
                label=_fmt_short_amount(amount),
                style=discord.ButtonStyle.primary if is_active else discord.ButtonStyle.secondary,
                row=row,
            )
            self.amount = int(amount)

        async def callback(self, interaction: discord.Interaction):
            view: QuickBetConfigView = self.view  # type: ignore[assignment]
            prefs = await asyncio.to_thread(view.save_prefs_fn, view.uid, quick_bet_amount=self.amount)
            view.rebuild(prefs)
            await interaction.response.edit_message(content=view.render_fn(prefs), view=view)


    class QuickBetConfigView(discord.ui.View):
        def __init__(
            self,
            uid: str,
            prefs: dict[str, Any],
            save_prefs_fn: Callable[..., dict[str, Any]],
            render_fn: Callable[[dict[str, Any]], str],
        ):
            super().__init__(timeout=180)
            self.uid = str(uid)
            self.save_prefs_fn = save_prefs_fn
            self.render_fn = render_fn
            self.prefs = prefs
            self.rebuild(prefs)

        def rebuild(self, prefs: dict[str, Any]) -> None:
            self.prefs = prefs
            self.clear_items()
            cur_amt = int(prefs.get("quick_bet_amount", 50))
            presets = list(prefs.get("presets") or [50, 100, 250, 500, 1000])[:5]
            for amt in presets:
                self.add_item(QuickBetPresetButton(amt, amt == cur_amt, row=0))

            edit_btn = discord.ui.Button(
                label="Sửa Lối Tắt",
                emoji="✏️",
                style=discord.ButtonStyle.secondary,
                row=1,
            )
            edit_btn.callback = self._on_edit_click
            self.add_item(edit_btn)

            all_on = bool(prefs.get("all_games_enabled", True))
            all_btn = discord.ui.Button(
                label=f"Tất Cả Game: {'BẬT' if all_on else 'TẮT'}",
                style=discord.ButtonStyle.success if all_on else discord.ButtonStyle.danger,
                row=1,
            )
            all_btn.callback = self._on_toggle_all
            self.add_item(all_btn)

            tx_on = bool(prefs.get("taixiu_enabled", True))
            tx_btn = discord.ui.Button(
                label="Tắt Game Này" if tx_on else "Bật Game Này",
                style=discord.ButtonStyle.danger if tx_on else discord.ButtonStyle.success,
                row=1,
            )
            tx_btn.callback = self._on_toggle_taixiu
            self.add_item(tx_btn)

        async def _on_edit_click(self, interaction: discord.Interaction):
            presets = list(self.prefs.get("presets") or [50, 100, 250, 500, 1000])[:5]
            cur_amt = int(self.prefs.get("quick_bet_amount", 50))
            await interaction.response.send_modal(
                QuickBetEditModal(self.uid, presets, cur_amt, self.save_prefs_fn, self.render_fn, self)
            )

        async def _on_toggle_all(self, interaction: discord.Interaction):
            new_val = not bool(self.prefs.get("all_games_enabled", True))
            prefs = await asyncio.to_thread(self.save_prefs_fn, self.uid, all_games_enabled=new_val)
            self.rebuild(prefs)
            await interaction.response.edit_message(content=self.render_fn(prefs), view=self)

        async def _on_toggle_taixiu(self, interaction: discord.Interaction):
            new_val = not bool(self.prefs.get("taixiu_enabled", True))
            prefs = await asyncio.to_thread(self.save_prefs_fn, self.uid, taixiu_enabled=new_val)
            self.rebuild(prefs)
            await interaction.response.edit_message(content=self.render_fn(prefs), view=self)


    class TaiXiuBetButton(discord.ui.Button):
        def __init__(self, pick: str, label: str, style: discord.ButtonStyle, row: int, emoji: str | None = None):
            super().__init__(label=label, style=style, row=row, emoji=emoji)
            self.pick = pick

        async def callback(self, interaction: discord.Interaction):
            view: TaiXiuPanelView = self.view  # type: ignore[assignment]
            await view.on_bet_cb(interaction, self.pick)


    class TaiXiuQuickBetButton(discord.ui.Button):
        def __init__(self, row: int = 0):
            super().__init__(label="Đặt Cược Nhanh", emoji="⚡", style=discord.ButtonStyle.primary, row=row)

        async def callback(self, interaction: discord.Interaction):
            view: TaiXiuPanelView = self.view  # type: ignore[assignment]
            await view.on_quick_config_cb(interaction)


    class TaiXiuPanelView(discord.ui.View):
        """Bảng đặt cược Tài Xỉu 5 hàng chuẩn mobile/desktop (tối đa 25 nút)."""

        def __init__(
            self,
            on_bet_cb: Callable[[discord.Interaction, str], Any],
            on_quick_config_cb: Callable[[discord.Interaction], Any],
            timeout: float = 45.0,
        ):
            super().__init__(timeout=timeout)
            self.on_bet_cb = on_bet_cb
            self.on_quick_config_cb = on_quick_config_cb

            # Hàng 0: Xỉu/Tài (xanh), Chẵn/Lẻ (đỏ), 3 (tím) — giống bố cục MingSengBot
            self.add_item(TaiXiuBetButton("xiu", "Xỉu (3-10)", discord.ButtonStyle.success, row=0))
            self.add_item(TaiXiuBetButton("tai", "Tài (11-18)", discord.ButtonStyle.success, row=0))
            self.add_item(TaiXiuBetButton("chan", "Chẵn", discord.ButtonStyle.danger, row=0))
            self.add_item(TaiXiuBetButton("le", "Lẻ", discord.ButtonStyle.danger, row=0))
            self.add_item(TaiXiuBetButton("3", "3", discord.ButtonStyle.primary, row=0))

            # Hàng 1: Tổng điểm 4..8
            for n in (4, 5, 6, 7, 8):
                self.add_item(TaiXiuBetButton(str(n), str(n), discord.ButtonStyle.primary, row=1))

            # Hàng 2: Tổng điểm 9..13
            for n in (9, 10, 11, 12, 13):
                self.add_item(TaiXiuBetButton(str(n), str(n), discord.ButtonStyle.primary, row=2))

            # Hàng 3: Tổng điểm 14..18
            for n in (14, 15, 16, 17, 18):
                self.add_item(TaiXiuBetButton(str(n), str(n), discord.ButtonStyle.primary, row=3))

            # Hàng 4: Nút Đặt Cược Nhanh riêng dưới cùng
            self.add_item(TaiXiuQuickBetButton(row=4))
