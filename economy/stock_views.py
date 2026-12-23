"""Discord UI Views cho Sàn Chứng Khoán tách từ economy/stock_ui.py."""
from __future__ import annotations

import asyncio
from typing import Any

try:
    import discord
except ImportError:
    discord = None


def build_stock_view_classes(su: Any) -> dict[str, Any]:
    discord = su.discord
    if discord is None:
        return {}
    STOCK_CATALOG = su.STOCK_CATALOG
    TIMEFRAMES = su.TIMEFRAMES
    _show_detail_message = su._show_detail_message
    build_stock_detail_embed = su.build_stock_detail_embed
    build_stock_hub_embed = su.build_stock_hub_embed
    buy_stock_v2 = su.buy_stock_v2
    sell_stock_v2 = su.sell_stock_v2
    get_user_holding = su.get_user_holding
    get_stock_history = su.get_stock_history
    render_stock_chart_png = su.render_stock_chart_png
    _make_select_options = su._make_select_options
    import economy.economy_plus as ep
    from services.db_core import _DB_LOCK, _connect
    ensure_and_drift_all_stocks_locked = su.ensure_and_drift_all_stocks_locked

    if discord is not None and hasattr(discord, "ui") and hasattr(discord.ui, "Modal") and hasattr(discord.ui, "View"):
        class StockTradeModal(discord.ui.Modal):
            def __init__(self, owner_id: str, sym: str, mode: str, timeframe: str):
                title = f"{'Mua' if mode == 'buy' else 'Bán'} Cổ Phiếu {sym}"
                super().__init__(title=title)
                self.owner_id = str(owner_id)
                self.sym = sym
                self.mode = mode
                self.timeframe = timeframe
                self.qty_input = discord.ui.TextInput(
                    label="Số lượng cổ phiếu",
                    placeholder="Ví dụ: 10",
                    required=True,
                    max_length=12,
                )
                self.add_item(self.qty_input)

            async def on_submit(self, interaction: discord.Interaction):
                if str(interaction.user.id) != self.owner_id:
                    await interaction.response.send_message("⚠️ Bạn không thể giao dịch thay phiên của người khác!", ephemeral=True)
                    return
                raw = self.qty_input.value.strip().replace(",", "").replace(".", "")
                if not raw.isdigit() or int(raw) <= 0:
                    await interaction.response.send_message("⚠️ Số lượng phải là số nguyên dương.", ephemeral=True)
                    return
                qty = int(raw)
                uname = getattr(interaction.user, "display_name", str(interaction.user.id))
                if self.mode == "buy":
                    _, msg = await asyncio.to_thread(buy_stock_v2, self.owner_id, uname, self.sym, qty)
                else:
                    _, msg = await asyncio.to_thread(sell_stock_v2, self.owner_id, uname, self.sym, qty)
                await interaction.response.send_message(msg, ephemeral=True)


        class StockHubView(discord.ui.View):
            def __init__(self, owner_id: str, stocks: dict[str, dict[str, Any]]):
                super().__init__(timeout=180)
                self.owner_id = str(owner_id)
                sel = discord.ui.Select(
                    placeholder="📊 Chọn công ty để xem và giao dịch...",
                    options=_make_select_options(stocks),
                    row=0,
                )
                sel.callback = self._on_select
                self.add_item(sel)

            async def _on_select(self, interaction: discord.Interaction):
                if str(interaction.user.id) != self.owner_id:
                    await interaction.response.send_message("⚠️ Đây là phiên sàn giao dịch của người khác. Gõ `scp` để mở riêng nhé!", ephemeral=True)
                    return
                sym = interaction.data["values"][0]
                await _show_detail_message(interaction, self.owner_id, sym, "1d")


        class StockDetailView(discord.ui.View):
            def __init__(self, owner_id: str, stocks: dict[str, dict[str, Any]], sym: str, timeframe: str, info: dict[str, Any], owned: int):
                super().__init__(timeout=180)
                self.owner_id = str(owner_id)
                self.sym = sym
                self.timeframe = timeframe
                self.stocks = stocks

                # Row 0: Select Menu đổi mã
                sel = discord.ui.Select(
                    placeholder=f"{info.get('emoji', '📈')} {sym} - {info['name']}"[:95],
                    options=_make_select_options(stocks, current_sym=sym),
                    row=0,
                )
                sel.callback = self._on_select_company
                self.add_item(sel)

                # Row 1: 4 nút khung thời gian (Giờ, Ngày, Tháng, Năm)
                for tf_key, (label, _, _, _) in TIMEFRAMES.items():
                    style = discord.ButtonStyle.primary if tf_key == timeframe else discord.ButtonStyle.secondary
                    btn = discord.ui.Button(label=label, style=style, row=1)
                    btn.callback = self._make_tf_cb(tf_key)
                    self.add_item(btn)

                # Row 2: Mua / Bán Cổ Phiếu
                can_buy = (not info.get("bankrupt")) and int(info.get("price", 0)) > 0
                buy_btn = discord.ui.Button(
                    label="Mua Cổ Phiếu",
                    emoji="📥",
                    style=discord.ButtonStyle.success,
                    disabled=not can_buy,
                    row=2,
                )
                buy_btn.callback = self._on_buy
                self.add_item(buy_btn)

                sell_btn = discord.ui.Button(
                    label="Bán Cổ Phiếu",
                    emoji="📤",
                    style=discord.ButtonStyle.danger,
                    disabled=(not can_buy or owned <= 0),
                    row=2,
                )
                sell_btn.callback = self._on_sell
                self.add_item(sell_btn)

            def _make_tf_cb(self, tf_key: str):
                async def _cb(interaction: discord.Interaction):
                    if str(interaction.user.id) != self.owner_id:
                        await interaction.response.send_message("⚠️ Gõ `scp` để mở sàn của riêng bạn nhé!", ephemeral=True)
                        return
                    await _show_detail_message(interaction, self.owner_id, self.sym, tf_key)
                return _cb

            async def _on_select_company(self, interaction: discord.Interaction):
                if str(interaction.user.id) != self.owner_id:
                    await interaction.response.send_message("⚠️ Gõ `scp` để mở sàn của riêng bạn nhé!", ephemeral=True)
                    return
                sym = interaction.data["values"][0]
                await _show_detail_message(interaction, self.owner_id, sym, self.timeframe)

            async def _on_buy(self, interaction: discord.Interaction):
                if str(interaction.user.id) != self.owner_id:
                    await interaction.response.send_message("⚠️ Gõ `scp` để mở sàn của riêng bạn nhé!", ephemeral=True)
                    return
                await interaction.response.send_modal(StockTradeModal(self.owner_id, self.sym, "buy", self.timeframe))

            async def _on_sell(self, interaction: discord.Interaction):
                if str(interaction.user.id) != self.owner_id:
                    await interaction.response.send_message("⚠️ Gõ `scp` để mở sàn của riêng bạn nhé!", ephemeral=True)
                    return
                await interaction.response.send_modal(StockTradeModal(self.owner_id, self.sym, "sell", self.timeframe))
    return {k: v for k, v in locals().items() if k.endswith(("View", "Modal", "Select", "Button"))}
