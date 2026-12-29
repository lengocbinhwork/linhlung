"""
game_panels.py — Giao diện Discord Embed + nút bấm tương tác (30s đếm ngược)
dựa theo UI thực tế của MingSengBot:
  - Bầu Cua (`sbc`, `sbaucua`) — tối đa 500,000 Ngân phiếu
  - Đèn Giao Thông (`sgt`, `sdgt`, `sgiaothong`) — Xanh x1.9 (50%), Vàng x3.2 (30%), Đỏ x6.5 (15%), Nổ x15 (5%)
  - Cao Thấp (`sct`, `scaothap`, `shilo`) — bài A..K, tối đa 1,000 Ngân phiếu
  - Panel `⚡ Đặt Cược Nhanh` dùng chung (ephemeral), có cảnh báo khi mức chung vượt giới hạn game.

Quy ước lệnh tiền tố: CHỈ dùng `s`/`S`, KHÔNG dùng dấu gạch dưới `_`.
"""
from __future__ import annotations

from shared.logger_setup import get_logger
from shared.app_state import get_state
from shared.errors import DB_ERRORS, DISCORD_ERRORS
from shared.win_announce import announce_big_win
_log = get_logger("game_panels")


import asyncio
import json
import random
import string
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

try:
    import discord
except ImportError:  # pragma: no cover
    discord = None  # type: ignore[assignment]

import economy.economy_plus as ep
from services.db_core import _DB_LOCK, _connect, clear_pending_round, record_pending_bet
from community.community_core import _bump_game_stat

_VN_TZ = timezone(timedelta(hours=7))

#: Nhãn hiển thị cho tin jackpot công khai.
GAME_LABELS: dict[str, str] = {
    "baucua": "Bầu Cua",
    "giaothong": "Đèn Giao Thông",
    "caothap": "Cao Thấp",
}

# ==============================================================================
# 1. CẤU HÌNH TRÒ CHƠI & GIỚI HẠN CƯỢC
# ==============================================================================
GAME_LIMITS: dict[str, dict[str, Any]] = {
    "baucua": {"title": "BẦU CUA", "emoji": "🦀", "min_bet": 1, "max_bet": 500_000, "presets": [10_000, 50_000, 100_000, 250_000, 500_000]},
    "giaothong": {"title": "ĐÈN GIAO THÔNG", "emoji": "🚦", "min_bet": 1, "max_bet": 500_000, "presets": [1_000, 5_000, 10_000, 50_000, 100_000]},
    "caothap": {"title": "CAO THẤP", "emoji": "🃏", "min_bet": 1, "max_bet": 1_000, "presets": [50, 100, 250, 500, 1_000]},
}

from shared.game_constants import TRAFFIC_LIGHTS, _roll_traffic_light, gen_short_id  # noqa: F401
from shared.runtime_hooks import register_panel_command_handler

CARD_RANKS: list[tuple[int, str]] = [
    (1, "A"), (2, "2"), (3, "3"), (4, "4"), (5, "5"), (6, "6"), (7, "7"),
    (8, "8"), (9, "9"), (10, "10"), (11, "J"), (12, "Q"), (13, "K"),
]

_ROUND_DURATION_SEC = 30.0
_ACTIVE_ROUNDS: dict[tuple[str, int], dict[str, Any]] = {}
_ROUND_BET_LOCK = threading.Lock()
_BG_PANEL_TASKS: set[asyncio.Task[Any]] = set()
_TRAFFIC_HISTORY: list[str] = []

def _as_positive_int(val: Any) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0

def _resolve_real_channel_id(channel: Any) -> int:
    """Trả về snowflake kênh thật, tránh nhầm id phòng ảo của ``EphemeralChannel``.

    ``EphemeralChannel.id`` là mã phòng ghép ``int(f"{base}{uid:020d}")`` (có đến 39 chữ
    số), không phải ID kênh Discord thật. Thứ tự ưu tiên:
      1. ``public_channel.id`` (kênh thật gắn vào interaction);
      2. ``parent_id`` (chỉ tin cậy khi đây là kênh ảo/private);
      3. ``channel.id`` (kênh Discord thật).
    """
    pub = getattr(channel, "public_channel", None)
    pub_id = _as_positive_int(getattr(pub, "id", None) if pub is not None else None)
    if pub_id:
        return pub_id
    is_virtual = bool(getattr(channel, "private", False)) or hasattr(channel, "public_channel")
    if is_virtual:
        parent_id = _as_positive_int(getattr(channel, "parent_id", None))
        if parent_id:
            return parent_id
    cid = _as_positive_int(getattr(channel, "id", None))
    if cid:
        return cid
    return _as_positive_int(getattr(channel, "parent_id", None))

def _now_dt() -> datetime:
    return datetime.now(_VN_TZ)


def _now_str() -> str:
    # ISO-8601 (YYYY-MM-DD HH:MM:SS) để sắp xếp chuỗi khớp thời gian thật, đồng bộ
    # với community/community_core.py và data migration chuẩn hóa game_rounds.created_at.
    return _now_dt().strftime("%Y-%m-%d %H:%M:%S")


def _gen_round_id() -> str:
    return gen_short_id()


def _fmt_short(val: int) -> str:
    if val >= 1_000_000 and val % 1_000_000 == 0:
        return f"{val // 1_000_000}m"
    if val >= 1_000 and val % 1_000 == 0:
        return f"{val // 1_000}k"
    return str(val)


def _draw_card(exclude_val: int | None = None) -> tuple[int, str]:
    pool = [c for c in CARD_RANKS if c[0] != exclude_val] if exclude_val is not None else CARD_RANKS
    return random.choice(pool)


def _get_quick_prefs(uid: str, game_key: str) -> dict[str, Any]:
    meta = GAME_LIMITS[game_key]
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute("SELECT * FROM user_game_prefs WHERE discord_id = ?", (str(uid),)).fetchone()
            if not row:
                return {
                    "quick_bet_amount": min(10_000, meta["max_bet"]),
                    "presets": list(meta["presets"]),
                    "all_games_enabled": True,
                    "game_enabled": True,
                }
            try:
                presets = json.loads(row["presets_json"] or "[]")
            except (ValueError, TypeError):
                presets = []
            if not presets:
                presets = list(meta["presets"])
            return {
                "quick_bet_amount": int(row["quick_bet_amount"] or 50),
                "presets": [int(x) for x in presets[:5]],
                "all_games_enabled": bool(row["all_games_enabled"]),
                "game_enabled": bool(row["taixiu_enabled"]),
            }


def _save_quick_prefs(uid: str, **updates: Any) -> None:
    cur = _get_quick_prefs(uid, "baucua")
    amt = int(updates.get("quick_bet_amount", cur["quick_bet_amount"]))
    presets = list(updates.get("presets", cur["presets"]))[:5]
    all_on = 1 if updates.get("all_games_enabled", cur["all_games_enabled"]) else 0
    g_on = 1 if updates.get("game_enabled", cur["game_enabled"]) else 0
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO user_game_prefs (discord_id, quick_bet_amount, presets_json, all_games_enabled, taixiu_enabled, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(discord_id) DO UPDATE SET quick_bet_amount=excluded.quick_bet_amount, "
                "presets_json=excluded.presets_json, all_games_enabled=excluded.all_games_enabled, "
                "taixiu_enabled=excluded.taixiu_enabled, updated_at=excluded.updated_at",
                (str(uid), amt, json.dumps(presets), all_on, g_on, _now_str()),
            )


def _save_round_db(round_id: str, game_type: str, channel_id: str, result_summary: str, dice_obj: Any, total: int, bets: dict[str, Any]) -> None:
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO game_rounds (round_id, game_type, channel_id, result_summary, dice_json, total, bets_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (round_id, game_type, str(channel_id), result_summary, json.dumps(dice_obj, ensure_ascii=False), int(total), json.dumps(bets, ensure_ascii=False), _now_str()),
            )


# ==============================================================================
# 2. XỬ LÝ ĐẶT CƯỢC TRONG PHIÊN & TỔNG KẾT
# ==============================================================================
def place_round_bet(
    round_state: dict[str, Any],
    uid: str,
    uname: str,
    pick: str,
    amount: int,
) -> tuple[bool, str]:
    gkey = round_state["game_key"]
    meta = GAME_LIMITS[gkey]
    bet = int(amount)
    if not round_state.get("active"):
        return False, "⏳ Phiên này đã kết thúc, hãy mở phiên mới!"
    if bet < meta["min_bet"] or bet > meta["max_bet"]:
        return False, f"⚠️ Mức cược **{meta['title']}** phải từ **{meta['min_bet']:,}** đến **{meta['max_bet']:,} {ep.COIN_ICON} Ngân phiếu**."
    with _ROUND_BET_LOCK:
        if not round_state.get("active"):
            return False, "⏳ Phiên này đã kết thúc, hãy mở phiên mới!"
        bets = round_state["bets"]
        if uid in bets:
            return False, f"⚠️ Bạn đã đặt cửa rồi trong phiên `{round_state['round_id']}`!"
        ok, rem = ep.atomic_spend_currency(uid, uname, "nganphieu", bet)
        if not ok:
            return False, f"⚠️ Ví bạn chỉ còn **{rem:,} {ep.COIN_ICON} Ngân phiếu**, không đủ cược **{bet:,} Ngân phiếu**."
        record_pending_bet(round_state["round_id"], gkey, uid, bet, uname, currency="nganphieu")
        bets[uid] = {"name": uname, "pick": pick, "amount": bet}
    return True, f"✅ **{uname}** đã đặt **{pick.upper()}** (**{bet:,} {ep.COIN_ICON} Ngân phiếu**) — còn **{rem:,} Ngân phiếu**."


def settle_traffic_round(round_state: dict[str, Any], result_key: str) -> list[str]:
    info = TRAFFIC_LIGHTS[result_key]
    mult = info["mult"]
    lines: list[str] = []
    for uid, b in round_state["bets"].items():
        amt = int(b["amount"])
        name = b["name"]
        if b["pick"] == result_key:
            payout = int((Decimal(amt) * Decimal(str(mult))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            profit = payout - amt
            bal = ep.add_currency(uid, name, "nganphieu", payout)
            _bump_game_stat(uid, name, total_won=profit)
            lines.append(f"• 🏆 **{name}** thắng **+{profit:,} {ep.COIN_ICON}** (x{mult}) → **{bal:,} Ngân phiếu**")
        else:
            _bump_game_stat(uid, name, total_lost=amt)
            lines.append(f"• ❌ **{name}** thua **-{amt:,} {ep.COIN_ICON}** ({TRAFFIC_LIGHTS[b['pick']]['emoji']} {TRAFFIC_LIGHTS[b['pick']]['label']})")
    return lines


def settle_hilo_round(round_state: dict[str, Any], base_val: int, next_val: int) -> tuple[str, list[str]]:
    if next_val > base_val:
        outcome = "cao"
        lbl = "CAO HƠN"
    elif next_val < base_val:
        outcome = "thap"
        lbl = "THẤP HƠN"
    else:
        outcome = "hoa"
        lbl = "HÒA"
    lines: list[str] = []
    for uid, b in round_state["bets"].items():
        amt = int(b["amount"])
        name = b["name"]
        if outcome == "hoa":
            bal = ep.add_currency(uid, name, "nganphieu", amt)
            lines.append(f"• 🤝 **{name}** hòa, hoàn **{amt:,} {ep.COIN_ICON}** → **{bal:,} Ngân phiếu**")
        elif b["pick"] == outcome:
            payout = amt * 2
            bal = ep.add_currency(uid, name, "nganphieu", payout)
            _bump_game_stat(uid, name, total_won=amt)
            lines.append(f"• 🏆 **{name}** thắng **+{amt:,} {ep.COIN_ICON}** → **{bal:,} Ngân phiếu**")
        else:
            _bump_game_stat(uid, name, total_lost=amt)
            lines.append(f"• ❌ **{name}** thua **-{amt:,} {ep.COIN_ICON}**")
    return lbl, lines


def settle_baucua_round(round_state: dict[str, Any], rolls: list[str]) -> list[str]:
    lines: list[str] = []
    for uid, b in round_state["bets"].items():
        amt = int(b["amount"])
        name = b["name"]
        cnt = rolls.count(b["pick"])
        em, lbl = ep.BAUCUA_ITEMS[b["pick"]]
        if cnt > 0:
            payout = amt * (cnt + 1)
            profit = payout - amt
            bal = ep.add_currency(uid, name, "nganphieu", payout)
            _bump_game_stat(uid, name, total_won=profit)
            lines.append(f"• 🏆 **{name}** ({em} {lbl} ×{cnt}) thắng **+{profit:,} {ep.COIN_ICON}** → **{bal:,} Ngân phiếu**")
        else:
            _bump_game_stat(uid, name, total_lost=amt)
            lines.append(f"• ❌ **{name}** ({em} {lbl}) thua **-{amt:,} {ep.COIN_ICON}**")
    return lines


# ==============================================================================
# 3. EMBED BUILDERS (GIỐNG BỐ CỤC MINGSEGBOT)
# ==============================================================================
def build_quick_bet_text(game_key: str, prefs: dict[str, Any]) -> str:
    meta = GAME_LIMITS[game_key]
    amt = int(prefs["quick_bet_amount"])
    all_on = bool(prefs["all_games_enabled"])
    g_on = bool(prefs["game_enabled"])
    status_line = f"🟢 **ĐANG BẬT: {amt:,}** {ep.COIN_ICON}" if (all_on and g_on) else "🔴 **ĐANG TẮT** (nhập tay qua khung pop-up)"
    warn = ""
    if all_on and g_on and amt > meta["max_bet"]:
        warn = f"\n⚠️ *Lưu ý: mức này vượt giới hạn tối đa (`{meta['max_bet']:,}`) của {meta['title']} {meta['emoji']}!*"
    presets_line = " • ".join(f"`#{i}` **{v:,}** {ep.COIN_ICON}" for i, v in enumerate(prefs["presets"][:5], 1))
    return (
        f"⚡ **ĐẶT CƯỢC NHANH — {meta['title']} {meta['emoji']}**\n"
        f"{status_line}\n"
        f"🌐 Chế độ Tất Cả Game: **{'ĐANG BẬT' if all_on else 'ĐANG TẮT'}** *(Mức chung: `{amt:,}` Ngân phiếu)*{warn}\n"
        f"💰 Giới hạn **{meta['title']}** {meta['emoji']}: `{meta['min_bet']:,}` – `{meta['max_bet']:,}` Ngân phiếu\n\n"
        f"⚡ **Cơ chế:** Khi bật, bấm trực tiếp vào ô cược sẽ tự động đặt ngay với mức đã chọn mà không cần nhập bảng!\n\n"
        f"📌 **5 Lối Tắt Của {meta['title']}** *(Bấm nút hàng trên để chọn)*\n{presets_line}\n"
        f"Bấm ✏️ *Sửa Lối Tắt* để đổi số Ngân phiếu • Bấm 🔴 *Tắt Game Này* để quay lại nhập tay."
    )


def build_baucua_embed(round_state: dict[str, Any]):
    if discord is None:
        return None
    rid = round_state["round_id"]
    embed = discord.Embed(
        title="Bầu Cua Linh Lung — Nhà cái đến từ Việt Nam! 🔥🔥🔥",
        description=(
            f"Chọn bầu, cua, tôm, cá, gà, hoặc nai để đặt cược. Sau khi chọn, hãy nhập số Ngân phiếu bạn muốn cược "
            f"(tối đa **500,000** {ep.COIN_ICON}). Trò chơi bắt đầu và đếm ngược **30 giây**.\n\n"
            f"ID phiên: `{rid}`"
        ),
        color=0x2B2D31,
    )
    return embed


def build_traffic_embed(round_state: dict[str, Any]):
    if discord is None:
        return None
    hist_icons = " ".join(TRAFFIC_LIGHTS[k]["emoji"] for k in _TRAFFIC_HISTORY[-10:]) or "*(Chưa có lịch sử)*"
    rid = round_state["round_id"]
    rno = round_state["round_no"]
    embed = discord.Embed(
        title=f"🚦 ĐÈN GIAO THÔNG #{rno}",
        description=(
            f"**Lịch sử 10 ván:** {hist_icons}\n\n"
            "> Chào mừng đến với Đèn Giao Thông! Bạn tin vào sự an toàn của Xanh, hay muốn thử vận may với "
            "Nổ (x15)? Hãy đặt cược ngay trước khi cột đèn chuyển màu!\n\n"
            f"ID phiên: `{rid}`"
        ),
        color=0xF59E0B,
    )
    embed.add_field(name="🟢 Xanh (x1.9)", value="*Tỉ lệ: 50%*", inline=True)
    embed.add_field(name="🟡 Vàng (x3.2)", value="*Tỉ lệ: 30%*", inline=True)
    embed.add_field(name="🔴 Đỏ (x6.5)", value="*Tỉ lệ: 15%*", inline=True)
    embed.add_field(name="⚡ NỔ (x15)", value="*Tỉ lệ: 5%*", inline=True)
    embed.set_footer(text="⏳ Còn 30s để đặt cược...")
    return embed


def build_hilo_embed(round_state: dict[str, Any]):
    if discord is None:
        return None
    base_rank = round_state["base_rank"]
    rid = round_state["round_id"]
    embed = discord.Embed(
        title="🃏 BẮT ĐẦU VÁN CAO THẤP",
        description=(
            f"Lá bài hiện tại là: **{base_rank}**\n\n"
            "Lá tiếp theo sẽ **Cao hơn** hay **Thấp hơn**?\n\n"
            "Cược trong **30 giây**!\n\n"
            f"ID phiên: `{rid}`"
        ),
        color=0x2B2D31,
    )
    embed.add_field(
        name="⏳ Thời Gian",
        value=f"Còn lại **30 giây** để cược.\nNhấn nút để cược (Tối đa **1,000** {ep.COIN_ICON}).",
        inline=False,
    )
    return embed


# ==============================================================================
# 4. DISCORD UI VIEWS & MODALS
# ==============================================================================
if discord is not None and hasattr(discord, "ui") and hasattr(discord.ui, "Button") and hasattr(discord.ui, "Modal") and hasattr(discord.ui, "View"):
    class ManualBetModal(discord.ui.Modal):
        amount_input = discord.ui.TextInput(label="Số Ngân phiếu muốn cược", placeholder="Ví dụ: 1000 hoặc 10k", required=True, max_length=20)

        def __init__(self, round_state: dict[str, Any], pick: str, label: str):
            super().__init__(title=f"Đặt cược: {label}")
            self.round_state = round_state
            self.pick = pick

        async def on_submit(self, interaction: discord.Interaction):
            amt = ep.parse_amount_token(self.amount_input.value)
            if amt is None:
                await interaction.response.send_message("⚠️ Số Ngân phiếu cược không hợp lệ!", ephemeral=True)
                return
            u = interaction.user
            uname = getattr(u, "display_name", None) or u.name
            ok, msg = await asyncio.to_thread(place_round_bet, self.round_state, str(u.id), uname, self.pick, amt)
            # Response của component KHÔNG kế thừa ephemeral của tin nhắn gốc: thiếu
            # ephemeral=True thì mỗi lượt đặt cược thành công lại đăng công khai vào kênh.
            await interaction.response.send_message(msg, ephemeral=True)

    class QuickEditModal(discord.ui.Modal, title="Sửa 5 Lối Tắt Đặt Cược Nhanh"):
        presets_input = discord.ui.TextInput(label="5 mức cược (cách nhau dấu phẩy)", placeholder="10k, 50k, 100k, 250k, 500k", required=True, max_length=100)

        def __init__(self, uid: str, game_key: str, parent: "SharedQuickBetView"):
            super().__init__()
            self.uid = uid
            self.game_key = game_key
            self.parent = parent
            cur = _get_quick_prefs(uid, game_key)
            self.presets_input.default = ", ".join(_fmt_short(x) for x in cur["presets"])

        async def on_submit(self, interaction: discord.Interaction):
            parsed = [ep.parse_amount_token(t) for t in self.presets_input.value.split(",")]
            vals = [v for v in parsed if v is not None]
            if not vals:
                await interaction.response.send_message("⚠️ Không đọc được mức cược nào hợp lệ!", ephemeral=True)
                return
            while len(vals) < 5:
                vals.append(vals[-1])
            await asyncio.to_thread(_save_quick_prefs, self.uid, presets=vals[:5], quick_bet_amount=vals[0])
            prefs = await asyncio.to_thread(_get_quick_prefs, self.uid, self.game_key)
            self.parent.rebuild(prefs)
            await interaction.response.edit_message(content=build_quick_bet_text(self.game_key, prefs), view=self.parent)

    class SharedQuickBetView(discord.ui.View):
        def __init__(self, uid: str, game_key: str):
            super().__init__(timeout=180)
            self.uid = str(uid)
            self.game_key = game_key
            self.rebuild(_get_quick_prefs(uid, game_key))

        def rebuild(self, prefs: dict[str, Any]) -> None:
            self.clear_items()
            cur_amt = int(prefs["quick_bet_amount"])
            for amt in prefs["presets"][:5]:
                is_cur = amt == cur_amt
                btn = discord.ui.Button(
                    label=_fmt_short(amt),
                    emoji="✅" if is_cur else ep.NGANPHIEU_ICON,
                    style=discord.ButtonStyle.success if is_cur else discord.ButtonStyle.secondary,
                    row=0,
                )
                async def _cb(interaction: discord.Interaction, a: int = amt):
                    await asyncio.to_thread(_save_quick_prefs, self.uid, quick_bet_amount=a)
                    p = await asyncio.to_thread(_get_quick_prefs, self.uid, self.game_key)
                    self.rebuild(p)
                    await interaction.response.edit_message(content=build_quick_bet_text(self.game_key, p), view=self)
                btn.callback = _cb
                self.add_item(btn)

            edit_btn = discord.ui.Button(label="Sửa Lối Tắt", emoji="✏️", style=discord.ButtonStyle.primary, row=1)
            async def _edit(interaction: discord.Interaction):
                await interaction.response.send_modal(QuickEditModal(self.uid, self.game_key, self))
            edit_btn.callback = _edit
            self.add_item(edit_btn)

            all_on = bool(prefs["all_games_enabled"])
            all_btn = discord.ui.Button(
                label=f"Tất Cả Game: {'BẬT' if all_on else 'TẮT'}",
                emoji="🌐",
                style=discord.ButtonStyle.success if all_on else discord.ButtonStyle.danger,
                row=1,
            )
            async def _toggle_all(interaction: discord.Interaction):
                await asyncio.to_thread(_save_quick_prefs, self.uid, all_games_enabled=not all_on)
                p = await asyncio.to_thread(_get_quick_prefs, self.uid, self.game_key)
                self.rebuild(p)
                await interaction.response.edit_message(content=build_quick_bet_text(self.game_key, p), view=self)
            all_btn.callback = _toggle_all
            self.add_item(all_btn)

            g_on = bool(prefs["game_enabled"])
            g_btn = discord.ui.Button(
                label="Tắt Game Này" if g_on else "Bật Game Này",
                style=discord.ButtonStyle.danger if g_on else discord.ButtonStyle.success,
                row=1,
            )
            async def _toggle_g(interaction: discord.Interaction):
                await asyncio.to_thread(_save_quick_prefs, self.uid, game_enabled=not g_on)
                p = await asyncio.to_thread(_get_quick_prefs, self.uid, self.game_key)
                self.rebuild(p)
                await interaction.response.edit_message(content=build_quick_bet_text(self.game_key, p), view=self)
            g_btn.callback = _toggle_g
            self.add_item(g_btn)

    async def _handle_bet_click(interaction: discord.Interaction, round_state: dict[str, Any], pick: str, label: str):
        u = interaction.user
        uid = str(u.id)
        uname = getattr(u, "display_name", None) or u.name
        gkey = round_state["game_key"]
        prefs = await asyncio.to_thread(_get_quick_prefs, uid, gkey)
        meta = GAME_LIMITS[gkey]
        if prefs["all_games_enabled"] and prefs["game_enabled"]:
            amt = int(prefs["quick_bet_amount"])
            if amt > meta["max_bet"]:
                await interaction.response.send_message(
                    f"⚠️ Mức đặt cược nhanh (`{amt:,}`) vượt giới hạn tối đa (`{meta['max_bet']:,}`) của **{meta['title']}**! Hãy bấm `⚡ Đặt Cược Nhanh` để chỉnh lại.",
                    ephemeral=True,
                )
                return
            ok, msg = await asyncio.to_thread(place_round_bet, round_state, uid, uname, pick, amt)
            await interaction.response.send_message(msg, ephemeral=True)
        else:
            await interaction.response.send_modal(ManualBetModal(round_state, pick, label))

    class BauCuaPanelView(discord.ui.View):
        def __init__(self, round_state: dict[str, Any]):
            super().__init__(timeout=_ROUND_DURATION_SEC + 5)
            self.round_state = round_state
            layout = [
                ("nai", "Nai", "🦌", 0), ("bau", "Bầu", "🍐", 0), ("ga", "Gà", "🐓", 0),
                ("ca", "Cá", "🐟", 1), ("cua", "Cua", "🦀", 1), ("tom", "Tôm", "🦐", 1),
            ]
            for key, lbl, em, row in layout:
                btn = discord.ui.Button(label=lbl, emoji=em, style=discord.ButtonStyle.secondary, row=row)
                async def _cb(interaction: discord.Interaction, k: str = key, lbl2: str = lbl):
                    await _handle_bet_click(interaction, self.round_state, k, lbl2)
                btn.callback = _cb
                self.add_item(btn)

            qbtn = discord.ui.Button(label="Đặt Cược Nhanh", emoji="⚡", style=discord.ButtonStyle.secondary, row=2)
            async def _qcb(interaction: discord.Interaction):
                uid = str(interaction.user.id)
                prefs = await asyncio.to_thread(_get_quick_prefs, uid, "baucua")
                await interaction.response.send_message(
                    build_quick_bet_text("baucua", prefs),
                    view=SharedQuickBetView(uid, "baucua"),
                    ephemeral=True,
                )
            qbtn.callback = _qcb
            self.add_item(qbtn)

    class TrafficLightPanelView(discord.ui.View):
        def __init__(self, round_state: dict[str, Any]):
            super().__init__(timeout=_ROUND_DURATION_SEC + 5)
            self.round_state = round_state
            for key in ("xanh", "vang", "do", "no"):
                info = TRAFFIC_LIGHTS[key]
                btn = discord.ui.Button(emoji=info["emoji"], style=discord.ButtonStyle.secondary, row=0)
                async def _cb(interaction: discord.Interaction, k: str = key, lbl2: str = info["label"]):
                    await _handle_bet_click(interaction, self.round_state, k, lbl2)
                btn.callback = _cb
                self.add_item(btn)

            qbtn = discord.ui.Button(label="Đặt Cược Nhanh", emoji="⚡", style=discord.ButtonStyle.secondary, row=1)
            async def _qcb(interaction: discord.Interaction):
                uid = str(interaction.user.id)
                prefs = await asyncio.to_thread(_get_quick_prefs, uid, "giaothong")
                await interaction.response.send_message(
                    build_quick_bet_text("giaothong", prefs),
                    view=SharedQuickBetView(uid, "giaothong"),
                    ephemeral=True,
                )
            qbtn.callback = _qcb
            self.add_item(qbtn)

    class HiLoPanelView(discord.ui.View):
        def __init__(self, round_state: dict[str, Any]):
            super().__init__(timeout=_ROUND_DURATION_SEC + 5)
            self.round_state = round_state
            hi = discord.ui.Button(label="Cao hơn", style=discord.ButtonStyle.success, row=0)
            lo = discord.ui.Button(label="Thấp hơn", style=discord.ButtonStyle.danger, row=0)
            async def _hi_cb(interaction: discord.Interaction):
                await _handle_bet_click(interaction, self.round_state, "cao", "Cao hơn")
            async def _lo_cb(interaction: discord.Interaction):
                await _handle_bet_click(interaction, self.round_state, "thap", "Thấp hơn")
            hi.callback = _hi_cb
            lo.callback = _lo_cb
            self.add_item(hi)
            self.add_item(lo)

            qbtn = discord.ui.Button(label="Đặt Cược Nhanh", emoji="⚡", style=discord.ButtonStyle.secondary, row=1)
            async def _qcb(interaction: discord.Interaction):
                uid = str(interaction.user.id)
                prefs = await asyncio.to_thread(_get_quick_prefs, uid, "caothap")
                await interaction.response.send_message(
                    build_quick_bet_text("caothap", prefs),
                    view=SharedQuickBetView(uid, "caothap"),
                    ephemeral=True,
                )
            qbtn.callback = _qcb
            self.add_item(qbtn)


# ==============================================================================
# 5. MỞ PHIÊN TƯƠNG TÁC (30 GIÂY)
# ==============================================================================
async def _launch_panel(channel, game_key: str) -> None:
    cid = _resolve_real_channel_id(channel)
    rk = (game_key, cid)
    if rk in _ACTIVE_ROUNDS and _ACTIVE_ROUNDS[rk].get("active"):
        await channel.send(f"⏳ Đang có một phiên **{GAME_LIMITS[game_key]['title']}** mở sẵn trong kênh này (`{_ACTIVE_ROUNDS[rk]['round_id']}`)!")
        return

    rid = _gen_round_id()
    state: dict[str, Any] = {
        "game_key": game_key,
        "round_id": rid,
        "channel_id": cid,
        "active": True,
        "bets": {},
    }
    if game_key == "giaothong":
        _st = get_state()
        state["round_no"] = _st.traffic_counter
        _st.traffic_counter += 1
        embed = build_traffic_embed(state)
        view = TrafficLightPanelView(state) if (discord is not None and hasattr(discord, "ui") and hasattr(discord.ui, "View") and hasattr(discord.ui, "Modal")) else None
    elif game_key == "caothap":
        b_val, b_rank = _draw_card()
        state["base_val"] = b_val
        state["base_rank"] = b_rank
        embed = build_hilo_embed(state)
        view = HiLoPanelView(state) if (discord is not None and hasattr(discord, "ui") and hasattr(discord.ui, "View") and hasattr(discord.ui, "Modal")) else None
    else:
        embed = build_baucua_embed(state)
        view = BauCuaPanelView(state) if (discord is not None and hasattr(discord, "ui") and hasattr(discord.ui, "View") and hasattr(discord.ui, "Modal")) else None

    _ACTIVE_ROUNDS[rk] = state
    msg_obj = await channel.send(embed=embed, view=view) if (embed is not None and view is not None) else await channel.send(f"🎲 Đã mở phiên {game_key} (`{rid}`)!")

    async def _finish():
        try:
            await asyncio.sleep(_ROUND_DURATION_SEC)
            # Đóng cửa cược và chốt ảnh chụp danh sách cược trong CÙNG khóa với
            # place_round_bet: nếu chỉ gán active=False (không khóa) thì một lượt cược
            # đang chờ DB có thể chèn vào dict sau khi settlement bắt đầu -> ví bị trừ mà
            # không được trả, hoặc "dictionary changed size during iteration" làm hỏng
            # toàn bộ lượt trả thưởng.
            with _ROUND_BET_LOCK:
                state["active"] = False
                state["bets_snapshot"] = dict(state.get("bets") or {})
            state["bets"] = state["bets_snapshot"]
            try:
                if view is not None:
                    for child in view.children:
                        child.disabled = True
                    await msg_obj.edit(view=view)
            except DISCORD_ERRORS as exc:
                import logging
                logging.getLogger(__name__).debug("disable_panel_failed: %s", exc)

            end_ts = _now_str()
            if game_key == "baucua":
                rolls = random.choices(list(ep.BAUCUA_ITEMS.keys()), k=3)
                r_icons = " ".join(ep.BAUCUA_ITEMS[x][0] for x in rolls)
                summary = await asyncio.to_thread(settle_baucua_round, state, rolls)
                await asyncio.to_thread(_save_round_db, rid, "baucua", str(cid), r_icons, rolls, 0, state["bets"])
                body = "\n".join(summary) if summary else "*(Không có ai đặt cược)*"
                await channel.send(f"Kết quả là:\n{r_icons}\n\n**Tổng kết**\n{body}\n\nKết thúc lúc: `{end_ts}`\nID phiên: `{rid}`")
            elif game_key == "giaothong":
                res_k = _roll_traffic_light()
                _TRAFFIC_HISTORY.append(res_k)
                if len(_TRAFFIC_HISTORY) > 10:
                    del _TRAFFIC_HISTORY[:-10]
                info = TRAFFIC_LIGHTS[res_k]
                summary = await asyncio.to_thread(settle_traffic_round, state, res_k)
                await asyncio.to_thread(_save_round_db, rid, "giaothong", str(cid), info["label"], [res_k], 0, state["bets"])
                body = "\n".join(summary) if summary else "*(Không có ai đặt cược)*"
                await channel.send(f"🚦 **KẾT QUẢ ĐÈN GIAO THÔNG #{state['round_no']}:** {info['emoji']} **{info['label']} (x{info['mult']})**\n\n**Tổng kết:**\n{body}\n\nKết thúc lúc: `{end_ts}`\nID phiên: `{rid}`")
            else:
                n_val, n_rank = _draw_card()
                lbl, summary = await asyncio.to_thread(settle_hilo_round, state, state["base_val"], n_val)
                await asyncio.to_thread(_save_round_db, rid, "caothap", str(cid), lbl, [state["base_rank"], n_rank], n_val, state["bets"])
                body = "\n".join(summary) if summary else "*(Không có ai đặt cược)*"
                await channel.send(
                    f"🃏 **KẾT QUẢ CAO THẤP**\n"
                    f"Lá bài đầu tiên: **{state['base_rank']}** → Lá bài tiếp theo: **{n_rank}** ({lbl})\n\n"
                    f"**Tổng kết:**\n{body}\n\nKết thúc lúc: `{end_ts}`\nID phiên: `{rid}`"
                )
            # Thắng lớn: đăng công khai ở kênh thật (bảng riêng vẫn ephemeral).
            await announce_big_win(
                getattr(channel, "public_channel", None) or channel,
                summary,
                game_label=GAME_LABELS.get(game_key, game_key),
                round_id=rid,
            )
        except Exception as exc:
            _log.info("%s", f'[GAME-PANEL] Lỗi kết thúc phiên {game_key} ({rid}): {exc}')
        finally:
            _ACTIVE_ROUNDS.pop(rk, None)
            try:
                await asyncio.to_thread(clear_pending_round, rid)
            except DB_ERRORS as p_exc:
                _log.warning("[GAME-PANEL] Lỗi xóa pending_bets (%s): %s", rid, p_exc)

    _t = asyncio.create_task(_finish())
    _BG_PANEL_TASKS.add(_t)
    _t.add_done_callback(_BG_PANEL_TASKS.discard)


async def handle_panel_command(message, cmd: str, args: list[str]) -> bool:
    """Xử lý mở bảng tương tác `sbc`, `sgt`, `sct` khi không truyền tham số cược tay."""
    if cmd in ("sbaucua", "sbc") and not args:
        await _launch_panel(message.channel, "baucua")
        return True
    if cmd in ("sgt", "sdgt", "sgiaothong", "strafficlight") and not args:
        await _launch_panel(message.channel, "giaothong")
        return True
    if cmd in ("sct", "scaothap", "shilo") and not args:
        await _launch_panel(message.channel, "caothap")
        return True
    return False


register_panel_command_handler(handle_panel_command)
