"""Router điều phối lệnh Economy Plus (tách khỏi economy_plus.py để gỡ 3 vòng import)."""

from __future__ import annotations

import asyncio
from decimal import Decimal, ROUND_HALF_UP

try:
    import discord
except ImportError:
    discord = None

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
    get_job_info_text,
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
from economy.job_ui import handle_job_ui_command
import economy.stock_ui as stock_ui


async def handle_economy_plus_command(message, content: str, cmd: str, args: list[str]) -> bool:
    """Xử lý các lệnh mở rộng Economy Plus. Trả True nếu đã xử lý."""
    author = message.author
    uid = str(author.id)
    uname = getattr(author, "display_name", None) or getattr(author, "name", uid)
    clean = (content or "").strip()

    # 1. Đa tiền tệ
    if cmd in ("sme", "stien", "smoney", "sbalanceplus"):
        target_id, target_name = uid, uname
        mentions = getattr(message, "mentions", None) or []
        if mentions:
            m = mentions[0]
            target_id = str(m.id)
            target_name = getattr(m, "display_name", None) or m.name
        reply = await asyncio.to_thread(format_multi_wallet, target_id, target_name)
        await message.channel.send(reply)
        return True

    if cmd in ("sdve", "svetoxu", "stickettogold", "sdoive"):
        qty = parse_amount_token(args[0], 100) if args else 1
        if qty is None:
            await message.channel.send("⚠️ Cú pháp: `sdve [số_vé]` (mặc định 1, tối đa 100).")
            return True
        _, reply = await asyncio.to_thread(convert_ticket_to_xu, uid, uname, qty)
        await message.channel.send(reply)
        return True

    if cmd in ("schuyen", "stangtien"):
        mentions = getattr(message, "mentions", None) or []
        non_mentions = [a for a in args if not (a.startswith("<@") and a.endswith(">"))]
        if not mentions or len(non_mentions) < 2:
            await message.channel.send("⚠️ Cú pháp: `schuyen @user <số_lượng> <xu|ve|kct|orbs|ruby>`.")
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

    # 2. Việc làm công ty (giao diện tương tác 5 bước từ job_ui.py)
    if await handle_job_ui_command(message, cmd):
        return True

    if cmd in ("sxinviec", "sapply"):
        if not args:
            await handle_job_ui_command(message, "sjob")
            return True
        _, reply = await asyncio.to_thread(apply_job, uid, uname, args[0])
        await message.channel.send(reply)
        return True

    # Lưu ý: sjobinfo / strangchu / srutluong / 7 lệnh sjob* đã được xử lý trong job_ui.handle_job_ui_command ở trên.

    if cmd in ("swork", "slamviec"):
        _, reply = await asyncio.to_thread(do_work_shift, uid, uname)
        await message.channel.send(reply)
        return True

    # 3. Cổ phiếu (Interactive Hub 21 mã + biểu đồ 4 khung thời gian + thuế 10% + trần 5%)
    if cmd in ("scp", "scophieu"):
        await stock_ui.send_stock_hub(message.channel, uid)
        return True

    if cmd in ("smuacp", "sbuycp"):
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

    if cmd in ("sbancp", "ssellcp"):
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

    if cmd in ("sdanhmuc", "sportfolio"):
        reply = await asyncio.to_thread(get_portfolio_text, uid, uname)
        await message.channel.send(reply)
        return True

    # 4. Minigames mới (gọi không tham số -> mở bảng Embed + nút bấm + Đặt Cược Nhanh 30s)
    if await handle_panel_command(message, cmd, args):
        return True

    if cmd in ("sgt", "sdgt", "sgiaothong", "strafficlight"):
        if len(args) < 2:
            await handle_panel_command(message, cmd, [])
            return True
        pick_k = args[0].strip().lower()
        pmap = {"xanh": "xanh", "g": "xanh", "vang": "vang", "vàng": "vang", "y": "vang", "do": "do", "đỏ": "do", "r": "do", "no": "no", "nổ": "no"}
        pk = pmap.get(pick_k)
        amt = parse_amount_token(args[1], _MAX_BET_DEFAULT)
        if not pk or amt is None:
            await message.channel.send("⚠️ Cú pháp: `sgt` (mở bảng) hoặc `sgt <xanh|vang|do|no> <số_xu>`.")
            return True
        ok, rem = await asyncio.to_thread(atomic_spend_currency, uid, uname, "xu", amt)
        if not ok:
            await message.channel.send(f"⚠️ Ví bạn không đủ **{amt:,} {COIN_ICON} Xu** (hiện có **{rem:,} Xu**).")
            return True
        rk = _roll_traffic_light()
        info = TRAFFIC_LIGHTS[rk]
        if rk == pk:
            payout = int((Decimal(str(amt)) * Decimal(str(info["mult"]))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            bal = await asyncio.to_thread(add_currency, uid, uname, "xu", payout)
            await message.channel.send(f"🚦 Đèn ra {info['emoji']} **{info['label']} (x{info['mult']})**! Thắng **+{payout - amt:,} {COIN_ICON}** → **{bal:,} Xu**.")
        else:
            await message.channel.send(f"🚦 Đèn ra {info['emoji']} **{info['label']} (x{info['mult']})**! Thua **-{amt:,} {COIN_ICON}** → **{rem:,} Xu**.")
        return True

    if cmd in ("sbaucua", "sbc"):
        if len(args) < 2:
            await message.channel.send("⚠️ Cú pháp: `sbc <bau|cua|tom|ca|ga|nai> <số_xu>`.")
            return True
        amt = parse_amount_token(args[1], _MAX_BET_DEFAULT)
        if amt is None:
            await message.channel.send("⚠️ Số Xu cược không hợp lệ.")
            return True
        _, reply = await asyncio.to_thread(play_baucua, uid, uname, args[0], amt)
        await message.channel.send(reply)
        return True

    if cmd in ("scf", "scoins"):
        if len(args) < 2:
            await message.channel.send("⚠️ Cú pháp: `scf <h|t|ngua|sap> <số_xu>`.")
            return True
        amt = parse_amount_token(args[1], _MAX_BET_DEFAULT)
        if amt is None:
            await message.channel.send("⚠️ Số Xu cược không hợp lệ.")
            return True
        _, reply = await asyncio.to_thread(play_coinflip, uid, uname, args[0], amt)
        await message.channel.send(reply)
        return True

    if cmd in ("sdice", "sxucxac"):
        if len(args) < 2 or not args[0].isdigit():
            await message.channel.send("⚠️ Cú pháp: `sdice <1-6> <số_xu>`.")
            return True
        amt = parse_amount_token(args[1], _MAX_BET_DEFAULT)
        if amt is None:
            await message.channel.send("⚠️ Số Xu cược không hợp lệ.")
            return True
        _, reply = await asyncio.to_thread(play_dice, uid, uname, int(args[0]), amt)
        await message.channel.send(reply)
        return True

    if cmd in ("sct", "scaothap", "shilo"):
        if len(args) < 2:
            await message.channel.send("⚠️ Cú pháp: `sct <cao|thap> <số_xu>`.")
            return True
        amt = parse_amount_token(args[1], _MAX_BET_DEFAULT)
        if amt is None:
            await message.channel.send("⚠️ Số Xu cược không hợp lệ.")
            return True
        _, reply = await asyncio.to_thread(play_hilo, uid, uname, args[0], amt)
        await message.channel.send(reply)
        return True

    if cmd in ("svq", "squayso", "svongquay"):
        mode = args[0] if args else "xu"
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
        if not args:
            await message.channel.send("⚠️ Cú pháp: `slixi <tổng_xu> [số_suất]` (mặc định 5 suất).")
            return True
        amt = parse_amount_token(args[0], 5_000_000)
        slots = int(args[1]) if len(args) > 1 and args[1].isdigit() else 5
        if amt is None:
            await message.channel.send("⚠️ Số Xu lì xì không hợp lệ.")
            return True
        ok, reply, eid = await asyncio.to_thread(create_red_envelope, uid, uname, amt, slots)
        red_view_cls = getattr(_ep, "RedEnvelopeView", None)
        if ok and discord is not None and hasattr(discord, "ui") and red_view_cls is not None:
            await message.channel.send(reply, view=red_view_cls(eid))
        else:
            await message.channel.send(reply)
        return True

    if cmd == "snhanlixi":
        if not args:
            await message.channel.send("⚠️ Cú pháp: `snhanlixi <mã_lì_xì>`.")
            return True
        _, reply = await asyncio.to_thread(claim_red_envelope, args[0], uid, uname)
        await message.channel.send(reply)
        return True

    # 5. Danh hiệu, tỉnh/thành & BXH mở rộng
    if cmd in ("sdanhhieu", "sdh"):
        _, reply = await asyncio.to_thread(handle_title_command, uid, uname, args)
        await message.channel.send(reply)
        return True

    if cmd in ("sprovince", "stinh"):
        prov = clean[len(clean.split()[0]):].strip() if clean else ""
        _, reply = await asyncio.to_thread(set_province, uid, uname, prov)
        await message.channel.send(reply)
        return True

    if cmd in ("sbxhkct", "sbxhorbs", "sbxhruby", "sbxhcp"):
        bkey = cmd.replace("sbxh", "")
        title, rows = await asyncio.to_thread(get_extended_leaderboard, bkey, 10)
        if not rows:
            await message.channel.send("📊 Chưa có dữ liệu xếp hạng cho mục này.")
            return True
        lines = [title] + [f"{i}. **{dn}** — {vt}" for i, (dn, vt) in enumerate(rows, 1)]
        await message.channel.send("\n".join(lines))
        return True

    return False
