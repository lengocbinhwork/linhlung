"""Router điều phối lệnh Economy Plus (tách khỏi economy_plus.py để gỡ 3 vòng import)."""

from __future__ import annotations

import asyncio
from decimal import Decimal, ROUND_HALF_UP

try:
    import discord
except ImportError:
    discord = None  # type: ignore[assignment]

import economy.economy_plus as _ep
from economy.economy_plus import (
    COIN_ICON,
    _MAX_BET_DEFAULT,
    add_currency,
    apply_job,
    atomic_spend_currency,
    claim_red_envelope,
    convert_ticket_to_xu,
    create_red_envelope,
    do_work_shift,
    format_multi_wallet,
    get_extended_leaderboard,
    get_portfolio_text,
    handle_title_command,
    parse_amount_token,
    play_baucua,
    play_coinflip,
    play_dice,
    play_guess_number,
    play_hilo,
    play_lucky_wheel,
    set_province,
    transfer_currency,
)
from shared.game_constants import TRAFFIC_LIGHTS, _roll_traffic_light
from shared.runtime_hooks import call_panel_command as handle_panel_command
from services.db_core import bump_game_stat as _bump_game_stat
from economy.job_ui import handle_job_ui_command
import economy.stock_ui as stock_ui

# Nhóm lệnh ví & chuyển tài sản.
WALLET_CMDS = frozenset({"sme", "stien", "smoney", "sbalanceplus"})
CONVERT_CMDS = frozenset({"sdve", "svetoxu", "stickettogold", "sdoive"})
TRANSFER_CMDS = frozenset({"schuyen", "stangtien"})
# Nhóm lệnh việc làm.
JOB_APPLY_CMDS = frozenset({"sxinviec", "sapply"})
JOB_WORK_CMDS = frozenset({"swork", "slamviec"})
# Nhóm lệnh chứng khoán.
STOCK_HUB_CMDS = frozenset({"scp", "scophieu"})
STOCK_BUY_CMDS = frozenset({"smuacp", "sbuycp"})
STOCK_SELL_CMDS = frozenset({"sbancp", "ssellcp"})
STOCK_PORTFOLIO_CMDS = frozenset({"sdanhmuc", "sportfolio"})
# Nhóm lệnh cá cược / minigame.
TRAFFIC_CMDS = frozenset({"sgt", "sdgt", "sgiaothong", "strafficlight"})
TRAFFIC_PICK_MAP = {
    "xanh": "xanh", "g": "xanh",
    "vang": "vang", "vàng": "vang", "y": "vang",
    "do": "do", "đỏ": "do", "r": "do",
    "no": "no", "nổ": "no",
}
# Nhóm lệnh hồ sơ / BXH.
TITLE_CMDS = frozenset({"sdanhhieu", "sdh"})
PROVINCE_CMDS = frozenset({"sprovince", "stinh"})


async def handle_economy_plus_command(message, content: str, cmd: str, args: list[str]) -> bool:
    """Xử lý các lệnh mở rộng Economy Plus. Trả True nếu đã xử lý."""
    author = message.author
    uid = str(author.id)
    uname = str(getattr(author, "display_name", None) or getattr(author, "name", None) or uid)
    clean = (content or "").strip()

    for handler in (
        _handle_wallet_commands,
        _handle_job_commands,
        _handle_stock_commands,
        _handle_betting_commands,
        _handle_profile_commands,
    ):
        if await handler(message, cmd, args, uid, uname, clean):
            return True
    return False


async def _handle_wallet_commands(message, cmd: str, args, uid: str, uname: str, clean: str) -> bool:
    """Lệnh 1: ví đa tiền tệ, đổi vé, chuyển tài sản."""
    if cmd in WALLET_CMDS:
        target_id, target_name = uid, uname
        mentions = getattr(message, "mentions", None) or []
        if mentions:
            m = mentions[0]
            target_id = str(m.id)
            target_name = getattr(m, "display_name", None) or m.name
        reply = await asyncio.to_thread(format_multi_wallet, target_id, target_name)
        await message.channel.send(reply)
        return True

    if cmd in CONVERT_CMDS:
        qty = parse_amount_token(args[0], 100) if args else 1
        if qty is None:
            await message.channel.send("⚠️ Cú pháp: `sdve [số_vé]` (mặc định 1, tối đa 100).")
            return True
        _, reply = await asyncio.to_thread(convert_ticket_to_xu, uid, uname, qty)
        await message.channel.send(reply)
        return True

    if cmd in TRANSFER_CMDS:
        mentions = getattr(message, "mentions", None) or []
        non_mentions = [a for a in args if not (a.startswith("<@") and a.endswith(">"))]
        if not mentions or len(non_mentions) < 2:
            await message.channel.send("⚠️ Cú pháp: `schuyen @user <số_lượng> <np|xu|vnk|vnm|vnn>`.")
            return True
        target = mentions[0]
        if getattr(target, "bot", False):
            await message.channel.send("⚠️ Không thể chuyển tài sản cho bot.")
            return True
        amt = parse_amount_token(non_mentions[0])
        if amt is None:
            await message.channel.send("⚠️ Số lượng không hợp lệ.")
            return True
        _, reply = await asyncio.to_thread(
            transfer_currency,
            uid,
            uname,
            str(target.id),
            getattr(target, "display_name", None) or target.name,
            non_mentions[1],
            amt,
        )
        await message.channel.send(reply)
        return True

    return False


async def _handle_job_commands(message, cmd: str, args, uid: str, uname: str, clean: str) -> bool:
    """Lệnh 2: việc làm công ty (giao diện tương tác 5 bước từ job_ui.py)."""
    if await handle_job_ui_command(message, cmd):
        return True

    if cmd in JOB_APPLY_CMDS:
        if not args:
            await handle_job_ui_command(message, "sjob")
            return True
        _, reply = await asyncio.to_thread(apply_job, uid, uname, args[0])
        await message.channel.send(reply)
        return True

    # Lưu ý: sjobinfo / strangchu / srutluong / 7 lệnh sjob* đã được xử lý trong job_ui.handle_job_ui_command ở trên.
    if cmd in JOB_WORK_CMDS:
        _, reply = await asyncio.to_thread(do_work_shift, uid, uname)
        await message.channel.send(reply)
        return True

    return False


async def _handle_stock_commands(message, cmd: str, args, uid: str, uname: str, clean: str) -> bool:
    """Lệnh 3: cổ phiếu (Interactive Hub 21 mã + biểu đồ 4 khung thời gian + thuế 10% + trần 5%)."""
    if cmd in STOCK_HUB_CMDS:
        await stock_ui.send_stock_hub(message.channel, uid)
        return True

    if cmd in STOCK_BUY_CMDS:
        if len(args) < 2:
            await message.channel.send("⚠️ Cú pháp: `smuacp <MÃ> <số_lượng>` (xem sàn bằng `scp`).")
            return True
        qty = parse_amount_token(args[1], 100_000)
        if qty is None:
            await message.channel.send("⚠️ Số lượng cổ phiếu không hợp lệ.")
            return True
        _, reply = await asyncio.to_thread(stock_ui.buy_stock_v2, uid, uname, args[0], qty)
        await message.channel.send(reply)
        return True

    if cmd in STOCK_SELL_CMDS:
        if len(args) < 2:
            await message.channel.send("⚠️ Cú pháp: `sbancp <MÃ> <số_lượng>`.")
            return True
        qty = parse_amount_token(args[1], 100_000)
        if qty is None:
            await message.channel.send("⚠️ Số lượng cổ phiếu không hợp lệ.")
            return True
        _, reply = await asyncio.to_thread(stock_ui.sell_stock_v2, uid, uname, args[0], qty)
        await message.channel.send(reply)
        return True

    if cmd in STOCK_PORTFOLIO_CMDS:
        reply = await asyncio.to_thread(get_portfolio_text, uid, uname)
        await message.channel.send(reply)
        return True

    return False


async def _handle_betting_commands(message, cmd: str, args, uid: str, uname: str, clean: str) -> bool:
    """Lệnh 4: minigames, đèn giao thông, lì xì."""
    # Gọi không tham số -> mở bảng Embed + nút bấm + Đặt Cược Nhanh
    if await handle_panel_command(message, cmd, args):
        return True

    if cmd in TRAFFIC_CMDS:
        return await _handle_traffic_light(message, args, uid, uname)
    if cmd in ("sbaucua", "sbc"):
        return await _handle_simple_bet(message, args, uid, uname, play_baucua, "`sbc <bau|cua|tom|ca|ga|nai> <số>`")
    if cmd in ("scf", "scoins"):
        return await _handle_simple_bet(message, args, uid, uname, play_coinflip, "`scf <h|t|ngua|sap> <số>`")
    if cmd in ("sdice", "sxucxac"):
        if len(args) < 2 or not args[0].isdigit():
            await message.channel.send("⚠️ Cú pháp: `sdice <1-6> <số>`.")
            return True
        amt = parse_amount_token(args[1], _MAX_BET_DEFAULT)
        if amt is None:
            await message.channel.send("⚠️ Số Ngân phiếu cược không hợp lệ.")
            return True
        _, reply = await asyncio.to_thread(play_dice, uid, uname, int(args[0]), amt)
        await message.channel.send(reply)
        return True
    if cmd in ("sct", "scaothap", "shilo"):
        return await _handle_simple_bet(message, args, uid, uname, play_hilo, "`sct <cao|thap> <số>`")
    if cmd in ("svq", "squayso", "svongquay"):
        mode = args[0] if args else "nganphieu"
        _, reply = await asyncio.to_thread(play_lucky_wheel, uid, uname, mode)
        await message.channel.send(reply)
        return True
    if cmd in ("sdoanso", "sguess"):
        if not args or not args[0].isdigit():
            await message.channel.send("⚠️ Cú pháp: `sdoanso <1-20>` (miễn phí, hồi chiêu 3 phút).")
            return True
        _, reply = await asyncio.to_thread(play_guess_number, uid, uname, int(args[0]))
        await message.channel.send(reply)
        return True
    if cmd == "slixi":
        return await _handle_red_envelope_create(message, args, uid, uname)
    if cmd == "snhanlixi":
        if not args:
            await message.channel.send("⚠️ Cú pháp: `snhanlixi <mã_lì_xì>`.")
            return True
        _, reply = await asyncio.to_thread(claim_red_envelope, args[0], uid, uname)
        await message.channel.send(reply)
        return True
    return False


async def _handle_simple_bet(message, args, uid: str, uname: str, player, usage: str) -> bool:
    """Cú pháp chung `<lựa_chọn> <số>` cho bầu cua / đồng xu / cao thấp."""
    if len(args) < 2:
        await message.channel.send(f"⚠️ Cú pháp: {usage}.")
        return True
    amt = parse_amount_token(args[1], _MAX_BET_DEFAULT)
    if amt is None:
        await message.channel.send("⚠️ Số Ngân phiếu cược không hợp lệ.")
        return True
    _, reply = await asyncio.to_thread(player, uid, uname, args[0], amt)
    await message.channel.send(reply)
    return True


async def _handle_traffic_light(message, args, uid: str, uname: str) -> bool:
    if len(args) < 2:
        await handle_panel_command(message, "sgt", [])
        return True
    pick_k = args[0].strip().lower()
    pk = TRAFFIC_PICK_MAP.get(pick_k)
    amt = parse_amount_token(args[1], _MAX_BET_DEFAULT)
    if not pk or amt is None:
        await message.channel.send("⚠️ Cú pháp: `sgt` (mở bảng) hoặc `sgt <xanh|vang|do|no> <số>`.")
        return True
    ok, rem = await asyncio.to_thread(atomic_spend_currency, uid, uname, "nganphieu", amt)
    if not ok:
        await message.channel.send(f"⚠️ Ví bạn không đủ **{amt:,} {COIN_ICON} Ngân phiếu** (hiện có **{rem:,} Ngân phiếu**).")
        return True
    rk = _roll_traffic_light()
    info = TRAFFIC_LIGHTS[rk]
    if rk == pk:
        payout = int((Decimal(str(amt)) * Decimal(str(info["mult"]))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        bal = await asyncio.to_thread(add_currency, uid, uname, "nganphieu", payout)
        await asyncio.to_thread(_bump_game_stat, uid, uname, total_won=payout - amt)
        await message.channel.send(
            f"🚦 Đèn ra {info['emoji']} **{info['label']} (x{info['mult']})**! Thắng **+{payout - amt:,} {COIN_ICON}** → **{bal:,} Ngân phiếu**."
        )
    else:
        await asyncio.to_thread(_bump_game_stat, uid, uname, total_lost=amt)
        await message.channel.send(
            f"🚦 Đèn ra {info['emoji']} **{info['label']} (x{info['mult']})**! Thua **-{amt:,} {COIN_ICON}** → **{rem:,} Ngân phiếu**."
        )
    return True


async def _handle_red_envelope_create(message, args, uid: str, uname: str) -> bool:
    if not args:
        await message.channel.send("⚠️ Cú pháp: `slixi <tổng_xu> [số_suất]` (mặc định 5 suất).")
        return True
    amt = parse_amount_token(args[0], 5_000_000)
    slots = int(args[1]) if len(args) > 1 and args[1].isdigit() else 5
    if amt is None:
        await message.channel.send("⚠️ Số Ngân phiếu lì xì không hợp lệ.")
        return True
    ok, reply, eid = await asyncio.to_thread(create_red_envelope, uid, uname, amt, slots)
    red_view_cls = getattr(_ep, "RedEnvelopeView", None)
    if ok and discord is not None and hasattr(discord, "ui") and red_view_cls is not None:
        await message.channel.send(reply, view=red_view_cls(eid))
    else:
        await message.channel.send(reply)
    return True


async def _handle_profile_commands(message, cmd: str, args, uid: str, uname: str, clean: str) -> bool:
    """Lệnh 5: danh hiệu, tỉnh/thành & BXH mở rộng."""
    if cmd in TITLE_CMDS:
        _, reply = await asyncio.to_thread(handle_title_command, uid, uname, args)
        await message.channel.send(reply)
        return True

    if cmd in PROVINCE_CMDS:
        prov = clean[len(clean.split()[0]):].strip() if clean else ""
        _, reply = await asyncio.to_thread(set_province, uid, uname, prov)
        await message.channel.send(reply)
        return True

    if cmd in ("sbxhkct", "sbxhorbs", "sbxhruby", "sbxhcp"):
        bkey = cmd[4:]
        title, rows = await asyncio.to_thread(get_extended_leaderboard, bkey, 10)
        if not rows:
            await message.channel.send("📊 Chưa có dữ liệu xếp hạng cho mục này.")
            return True
        lines = [title] + [f"{i}. **{dn}** — {vt}" for i, (dn, vt) in enumerate(rows, 1)]
        await message.channel.send("\n".join(lines))
        return True

    return False
