"""Module hoạt động thành viên, Danh Vọng/Level và bảng nút môn phái (tách từ community_features.py)."""

from __future__ import annotations

from shared.logger_setup import get_logger
from shared.errors import DISCORD_ERRORS
_log = get_logger("community_activity")


import asyncio
from datetime import datetime, timedelta, timezone
import os
import random
import time
from typing import Any

from shared.config import (
    HALL_OF_FAME_CHANNEL_ID,
    get_activity_roles_config,
    get_sects_roles_config,
)
from services.db_core import _DB_LOCK, _connect
from shared.runtime_hooks import upsert_member_profile
from services.utils import format_member_roles_str, get_member_roles

COIN_ICON = (os.getenv("NGANPHIEU_ICON") or os.getenv("COIN_ICON") or "🪙").strip() or "🪙"

try:
    import discord
except ImportError:  # pragma: no cover
    discord = None

_VN_TZ = timezone(timedelta(hours=7))


def _now_iso() -> str:
    return datetime.now(_VN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _xp_for_next_level(level: int) -> int:
    lvl = max(0, int(level))
    return 100 + lvl * 55


def add_coins(discord_id: str, delta: int, display_name: str = "") -> int:
    uid = str(discord_id)
    now_s = _now_iso()
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO economy_wallets (discord_id, display_name, balance, last_daily_date, streak, updated_at) "
                "VALUES (?, ?, 100, '', 0, ?)",
                (uid, (display_name or uid)[:80], now_s),
            )
            conn.execute(
                "UPDATE economy_wallets SET balance = MAX(0, balance + ?), "
                "display_name = COALESCE(NULLIF(?, ''), display_name), updated_at = ? WHERE discord_id = ?",
                (int(delta), (display_name or "")[:80], now_s, uid),
            )
            row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            return int(row["balance"]) if row else 0


def record_tx(
    discord_id: str, tx_type: str, amount: int, balance_after: int, note: str = "", currency: str = "nganphieu"
) -> None:
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO game_transactions (discord_id, tx_type, amount, balance_after, currency, note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (str(discord_id), str(tx_type)[:32], int(amount), int(balance_after), str(currency or "nganphieu")[:24], str(note)[:180], _now_iso()),
            )


# ==============================================================================
# 4. HỆ THỐNG CẤP ĐỘ & 5 BẬC ĐÀI VINH DANH (CHAT CHUNG → ĐÀI VINH DANH)
# ==============================================================================
def _resolve_tier_for_level(level: int) -> dict[str, Any]:
    tiers = sorted(get_activity_roles_config().get("tiers") or [], key=lambda x: int(x.get("min_level", 0)))
    chosen = {"level": 0, "min_level": 0, "emoji": "🌱", "title": "Phàm Nhân", "label": "Mới vào", "role_id": 0, "reward_coins": 0, "perks": ""}
    for t in tiers:
        if level >= int(t.get("min_level", 0)):
            chosen = t
    return chosen


def get_user_activity(discord_id: str) -> dict[str, Any]:
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute("SELECT * FROM member_activity WHERE discord_id = ?", (uid,)).fetchone()
            if row:
                return dict(row)
            return {"discord_id": uid, "display_name": "", "msg_count": 0, "xp": 0, "level": 0, "current_tier": 0}


def record_chat_activity(discord_id: str, display_name: str) -> tuple[int, int, dict[str, Any] | None]:
    """Ghi nhận tin nhắn ở Chat chung. Trả về (new_level, msg_count, promoted_tier | None)."""
    cfg = get_activity_roles_config()
    cooldown = float(cfg.get("cooldown_sec_per_msg", 8))
    xp_gain = random.randint(int(cfg.get("xp_min_per_msg", 15)), int(cfg.get("xp_max_per_msg", 25)))
    uid = str(discord_id)
    now_t = time.time()

    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute("SELECT * FROM member_activity WHERE discord_id = ?", (uid,)).fetchone()
            if row:
                if (now_t - float(row["last_counted_ts"] or 0.0)) < cooldown:
                    return int(row["level"] or 0), int(row["msg_count"] or 0), None
                new_cnt = int(row["msg_count"] or 0) + 1
                xp = int(row["xp"] or 0) + xp_gain
                lvl = int(row["level"] or 0)
                cur_tier_num = int(row["current_tier"] or 0)
            else:
                new_cnt = 1
                xp = xp_gain
                lvl = 0
                cur_tier_num = 0

            # Lên cấp tự động
            while xp >= _xp_for_next_level(lvl):
                xp -= _xp_for_next_level(lvl)
                lvl += 1

            tier_obj = _resolve_tier_for_level(lvl)
            new_tier_num = int(tier_obj.get("level", 0))
            promoted = tier_obj if new_tier_num > cur_tier_num else None

            if row:
                conn.execute(
                    "UPDATE member_activity SET display_name = ?, msg_count = ?, xp = ?, level = ?, current_tier = ?, last_counted_ts = ?, updated_at = ? WHERE discord_id = ?",
                    (display_name[:80], new_cnt, xp, lvl, max(cur_tier_num, new_tier_num), now_t, _now_iso(), uid),
                )
            else:
                conn.execute(
                    "INSERT INTO member_activity (discord_id, display_name, msg_count, xp, level, current_tier, last_counted_ts, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (uid, display_name[:80], new_cnt, xp, lvl, new_tier_num, now_t, _now_iso()),
                )
            return lvl, new_cnt, promoted


def get_activity_leaderboard(limit: int = 10) -> list[dict[str, Any]]:
    with _DB_LOCK:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT discord_id, display_name, level, xp, msg_count, current_tier FROM member_activity ORDER BY level DESC, xp DESC, msg_count DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [dict(r) for r in rows]


async def process_hall_of_fame_activity(message, bot) -> None:
    if not getattr(message, "guild", None) or getattr(message.author, "bot", False):
        return
    uname = getattr(message.author, "display_name", None) or message.author.name
    lvl, msg_cnt, tier = await asyncio.to_thread(record_chat_activity, str(message.author.id), uname)
    if not tier:
        return

    reward = int(tier.get("reward_coins", 0))
    if reward > 0:
        bal_after = await asyncio.to_thread(add_coins, str(message.author.id), reward, uname)
        await asyncio.to_thread(record_tx, str(message.author.id), "hof_reward", reward, int(bal_after), f"Đạt bậc {tier.get('title')} (Lv.{lvl})")

    role_id = int(tier.get("role_id", 0) or 0)
    role_granted_txt = ""
    if role_id and hasattr(message.author, "add_roles"):
        role = message.guild.get_role(role_id)
        if role is not None:
            try:
                await message.author.add_roles(role, reason=f"Đạt bậc {tier.get('title')} (Lv.{lvl})")
                role_granted_txt = f" • Đã cấp vai trò **{role.name}**"
            except DISCORD_ERRORS as re_err:
                _log.info("%s", f'[HOF] Không cấp được role {role_id}: {re_err}')

    if HALL_OF_FAME_CHANNEL_ID:
        hof_ch = bot.get_channel(HALL_OF_FAME_CHANNEL_ID)
        if hof_ch is None:
            try:
                hof_ch = await bot.fetch_channel(HALL_OF_FAME_CHANNEL_ID)
            except DISCORD_ERRORS as _fe:
                _log.info("%s", f'[HOF] Không tìm thấy kênh Đài Vinh Danh {HALL_OF_FAME_CHANNEL_ID}: {_fe}')
                hof_ch = None
        if hof_ch is not None:
            reward_txt = f" • Thưởng **+{reward:,} Ngân phiếu {COIN_ICON}**" if reward > 0 else ""
            try:
                desc = (
                    f"Chúc mừng <@{message.author.id}> đã đạt **Level {lvl}** (**{msg_cnt} tin nhắn**) "
                    f"và tiến cấp thành **{tier.get('title')}**{role_granted_txt}{reward_txt}!\n"
                    f"• Quyền lợi: *{tier.get('perks', '')}*"
                )
                avatar_obj = getattr(message.author, "display_avatar", None) or getattr(message.author, "avatar", None)
                avatar_url = str(getattr(avatar_obj, "url", "") or "")
                if discord is not None and hasattr(discord, "Embed"):
                    emb = discord.Embed(
                        title=f"{tier.get('emoji', '🌟')} VINH DANH THĂNG CẤP ĐÀI VINH DANH",
                        description=desc,
                        color=0xF59E0B,
                    )
                    if avatar_url.startswith(("http://", "https://")):
                        emb.set_author(name=str(uname)[:256], icon_url=avatar_url)
                        emb.set_thumbnail(url=avatar_url)
                    emb.set_footer(text=f"Bậc: {tier.get('title', '')} • Level {lvl}")
                    await hof_ch.send(content=f"<@{message.author.id}>", embed=emb)
                else:
                    await hof_ch.send(
                        f"{tier.get('emoji', '🌟')} **VINH DANH THĂNG CẤP ĐÀI VINH DANH** {tier.get('emoji', '🌟')}\n{desc}"
                    )
            except DISCORD_ERRORS as hof_err:
                _log.info("%s", f'[HOF] Không gửi được thông báo thăng cấp vào kênh {HALL_OF_FAME_CHANNEL_ID}: {hof_err}')


# ==============================================================================
# 5. BẢNG NÚT BẤM 8 LƯU PHÁI (KÊNH LƯU PHÁI ĐƯỜNG)
# ==============================================================================
if discord is not None:
    class SectSelectButton(discord.ui.Button):
        def __init__(self, sect_cfg: dict[str, Any], row: int):
            super().__init__(
                label=str(sect_cfg.get("label") or sect_cfg.get("key")),
                emoji=str(sect_cfg.get("emoji") or "") or None,
                style=discord.ButtonStyle.secondary,
                custom_id=f"linhlung_sect:{sect_cfg.get('key')}",
                row=row,
            )
            self.sect_cfg = sect_cfg

        async def callback(self, interaction: discord.Interaction):
            member = interaction.user
            guild = interaction.guild
            sect_label = str(self.sect_cfg.get("label") or self.sect_cfg.get("key"))
            all_sects = get_sects_roles_config().get("sects") or []
            role_note = ""
            if guild is not None and isinstance(member, discord.Member):
                target_rid = int(self.sect_cfg.get("role_id", 0) or 0)
                other_rids = [
                    int(s.get("role_id", 0) or 0)
                    for s in all_sects
                    if int(s.get("role_id", 0) or 0) > 0 and int(s.get("role_id", 0) or 0) != target_rid
                ]
                try:
                    to_remove = [guild.get_role(r) for r in other_rids if guild.get_role(r) in member.roles]
                    if to_remove:
                        await member.remove_roles(*to_remove, reason="Đổi lưu phái")
                    if target_rid:
                        t_role = guild.get_role(target_rid)
                        if t_role is not None:
                            await member.add_roles(t_role, reason=f"Chọn lưu phái {sect_label}")
                            role_note = f" và đã gắn vai trò **{t_role.name}**"
                except DISCORD_ERRORS as e:
                    _log.info("%s", f'[SECT-BTN] Lỗi cập nhật role: {e}')

            d_name = getattr(member, "display_name", None) or member.name
            r_str = format_member_roles_str(get_member_roles(member))
            await asyncio.to_thread(upsert_member_profile, d_name, str(member.id), r_str, sect_label)
            await interaction.response.send_message(
                f"✅ Bạn đã chọn lưu phái **{sect_label}**{role_note}!",
                ephemeral=True,
            )


    class SectButtonPanelView(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=None)
            sects = (get_sects_roles_config().get("sects") or [])[:8]
            for idx, sc in enumerate(sects):
                self.add_item(SectSelectButton(sc, row=0 if idx < 4 else 1))


if 'SectButtonPanelView' not in globals():
    SectButtonPanelView = None


async def send_sect_button_panel(channel) -> bool:
    if discord is None or channel is None:
        return False
    embed = discord.Embed(
        title="⚔️ NHẬP MÔN BÁO DANH — CHỌN 1 TRONG 8 LƯU PHÁI",
        description=(
            "Chào mừng đệ tử gia nhập **Linh Lung**!\n"
            "Bấm nút lưu phái tương ứng bên dưới để ghi danh vào sổ bang hội "
            "(có thể bấm lại bất cứ lúc nào để đổi phái)."
        ),
        color=0x0F766E,
    )
    await channel.send(embed=embed, view=SectButtonPanelView())
    return True
