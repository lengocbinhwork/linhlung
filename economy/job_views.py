"""Discord UI Views cho Hệ Thống Nghề Nghiệp tách từ economy/job_ui.py."""
from __future__ import annotations

import asyncio
from typing import Any

try:
    import discord
except ImportError:
    discord = None


def build_job_view_classes(ju: Any) -> dict[str, Any]:
    discord = ju.discord
    if discord is None:
        return {}
    CORPORATIONS = ju.CORPORATIONS
    CONTRACT_OPTIONS = ju.CONTRACT_OPTIONS
    build_job_hub_embed = ju.build_job_hub_embed
    build_company_detail_embed = ju.build_company_detail_embed
    build_eligibility_embed = ju.build_eligibility_embed
    build_contract_embed = ju.build_contract_embed
    build_confirm_embed = ju.build_confirm_embed
    check_application_eligibility = ju.check_application_eligibility
    submit_job_application = ju.submit_job_application
    resign_job = ju.resign_job
    get_company_headcount = ju.get_company_headcount
    import economy.economy_plus as ep

    if discord is not None and hasattr(discord, "ui") and hasattr(discord.ui, "Select"):
        class JobHubView(discord.ui.View):
            def __init__(self, author_id: int):
                super().__init__(timeout=300)
                self.author_id = int(author_id)
                options = [
                    discord.SelectOption(
                        label=f"{code} - {info['name']}"[:100],
                        value=code,
                        description=info["short_desc"][:100],
                        emoji=info["emoji"],
                    )
                    for code, info in CORPORATIONS.items()
                ]
                sel = discord.ui.Select(placeholder="🏢 Chọn công ty để xem chi tiết...", options=options, row=0)
                sel.callback = self._on_select
                self.add_item(sel)

            async def _on_select(self, interaction: discord.Interaction):
                if interaction.user.id != self.author_id:
                    await interaction.response.send_message("⚠️ Hãy tự gõ `sjob` để mở bảng xin việc của bạn.", ephemeral=True)
                    return
                code = interaction.data["values"][0]
                staff = await asyncio.to_thread(get_company_headcount, code)
                await interaction.response.edit_message(
                    embed=build_company_detail_embed(code, staff),
                    view=CompanyDetailView(self.author_id, code),
                )

        class CompanyDetailView(discord.ui.View):
            def __init__(self, author_id: int, code: str):
                super().__init__(timeout=300)
                self.author_id = int(author_id)
                self.code = code

                apply_btn = discord.ui.Button(label="Xin Việc", emoji="📩", style=discord.ButtonStyle.success, row=0)
                apply_btn.callback = self._on_apply
                back_btn = discord.ui.Button(label="Quay Lại", emoji="↩️", style=discord.ButtonStyle.secondary, row=0)
                back_btn.callback = self._on_back
                self.add_item(apply_btn)
                self.add_item(back_btn)

            async def _on_apply(self, interaction: discord.Interaction):
                if interaction.user.id != self.author_id:
                    await interaction.response.send_message("⚠️ Đây không phải phiên của bạn.", ephemeral=True)
                    return
                uname = getattr(interaction.user, "display_name", None) or interaction.user.name
                all_ok, checks, _ = await asyncio.to_thread(check_application_eligibility, str(self.author_id), self.code)
                await interaction.response.edit_message(
                    embed=build_eligibility_embed(uname, self.code, checks, all_ok),
                    view=EligibilityView(self.author_id, self.code, all_ok),
                )

            async def _on_back(self, interaction: discord.Interaction):
                if interaction.user.id != self.author_id:
                    await interaction.response.send_message("⚠️ Đây không phải phiên của bạn.", ephemeral=True)
                    return
                await interaction.response.edit_message(embed=build_job_hub_embed(), view=JobHubView(self.author_id))

        class EligibilityView(discord.ui.View):
            def __init__(self, author_id: int, code: str, all_ok: bool):
                super().__init__(timeout=300)
                self.author_id = int(author_id)
                self.code = code

                nxt_btn = discord.ui.Button(
                    label="Tiếp Theo",
                    emoji="➡️",
                    style=discord.ButtonStyle.success,
                    disabled=not all_ok,
                    row=0,
                )
                nxt_btn.callback = self._on_next
                cancel_btn = discord.ui.Button(label="Hủy", emoji="❌", style=discord.ButtonStyle.danger, row=0)
                cancel_btn.callback = self._on_cancel
                self.add_item(nxt_btn)
                self.add_item(cancel_btn)

            async def _on_next(self, interaction: discord.Interaction):
                if interaction.user.id != self.author_id:
                    await interaction.response.send_message("⚠️ Đây không phải phiên của bạn.", ephemeral=True)
                    return
                await interaction.response.edit_message(
                    embed=build_contract_embed(self.code),
                    view=ContractSelectView(self.author_id, self.code),
                )

            async def _on_cancel(self, interaction: discord.Interaction):
                if interaction.user.id != self.author_id:
                    return
                await interaction.response.edit_message(content="❌ Đã hủy đơn xin việc.", embed=None, view=None)

        class ContractSelectView(discord.ui.View):
            def __init__(self, author_id: int, code: str):
                super().__init__(timeout=300)
                self.author_id = int(author_id)
                self.code = code
                for days, pen in CORPORATIONS[code].get("contracts", CONTRACT_OPTIONS):
                    btn = discord.ui.Button(
                        label=f"{days} ngày (phạt {pen} Văn ngọc khóa)",
                        style=discord.ButtonStyle.primary,
                        row=0,
                    )
                    async def _cb(interaction: discord.Interaction, d: int = days, p: int = pen):
                        if interaction.user.id != self.author_id:
                            await interaction.response.send_message("⚠️ Đây không phải phiên của bạn.", ephemeral=True)
                            return
                        uname = getattr(interaction.user, "display_name", None) or interaction.user.name
                        await interaction.response.edit_message(
                            embed=build_confirm_embed(uname, self.code, d, p),
                            view=ConfirmApplicationView(self.author_id, self.code, d, p),
                        )
                    btn.callback = _cb
                    self.add_item(btn)

        class ConfirmApplicationView(discord.ui.View):
            def __init__(self, author_id: int, code: str, days: int, penalty: int):
                super().__init__(timeout=300)
                self.author_id = int(author_id)
                self.code = code
                self.days = days
                self.penalty = penalty
                submit_btn = discord.ui.Button(label="Nộp Đơn", emoji="✅", style=discord.ButtonStyle.success, row=0)
                submit_btn.callback = self._on_submit
                self.add_item(submit_btn)

            async def _on_submit(self, interaction: discord.Interaction):
                if interaction.user.id != self.author_id:
                    await interaction.response.send_message("⚠️ Đây không phải phiên của bạn.", ephemeral=True)
                    return
                uname = getattr(interaction.user, "display_name", None) or interaction.user.name
                ok, msg = await asyncio.to_thread(submit_job_application, str(self.author_id), uname, self.code, self.days, self.penalty)
                await interaction.response.edit_message(content=msg, embed=None, view=None)
    return {k: v for k, v in locals().items() if k.endswith(("View", "Modal", "Select", "Button"))}
