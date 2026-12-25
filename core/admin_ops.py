"""Nghiệp vụ quản trị 5 loại tiền tệ — dùng chung cho lệnh gõ tay và Bảng Điều Khiển Admin.

Tách khỏi ``core/admin_panel.py`` để ``core/commands.py`` gọi lại được phần xử lý
mà không phải kéo theo toàn bộ UI Discord (và không tạo vòng import).

Mọi thao tác đều:
1. Gọi hàm DB nguyên tử trong ``economy.economy_plus`` (transaction SQLite, ghi
   ``game_transactions``, đồng bộ ``game_stats.tickets`` khi là Xu).
2. Ghi ``audit_logs`` qua ``services.db_core.log_admin_audit``.
3. Gửi audit log về kênh ``BOT_LOG_CHANNEL_ID`` (admin, đối tượng/số người nhận,
   loại tiền, trước → sau, lý do).
"""
from __future__ import annotations

import asyncio
import sqlite3
from typing import Any, Iterable

from core.logger_setup import get_logger
from economy.economy_plus import CURRENCY_META, admin_adjust_currency, admin_gift_all, normalize_currency
from services.db_core import log_admin_audit
from services.discord_sender import get_bot_client, send_bot_log
from shared.errors import DISCORD_ERRORS

_log = get_logger("admin_ops")

#: Thứ tự hiển thị chuẩn của 5 loại tiền (Ngân phiếu → Xu → 3 loại Văn ngọc).
ADMIN_CURRENCY_KEYS: tuple[str, ...] = ("nganphieu", "xu", "vanngockhoa", "vanngocmay", "vanngocnap")

#: Trần cộng/trừ mỗi lần cho một người (chống gõ nhầm).
MAX_ADJUST_AMOUNT = 1_000_000_000
#: Trần phát quà all cho mỗi ví.
MAX_GIFT_AMOUNT = 100_000_000


def currency_label(currency_key: str) -> str:
    """Nhãn tiếng Việt của loại tiền (chấp nhận viết tắt/key cũ)."""
    ckey = normalize_currency(currency_key)
    return str(CURRENCY_META[ckey]["label"]) if ckey else str(currency_key)


def currency_abbr(currency_key: str) -> str:
    ckey = normalize_currency(currency_key)
    return str(CURRENCY_META[ckey]["abbr"]) if ckey else ""


def currency_icon(currency_key: str) -> str:
    ckey = normalize_currency(currency_key)
    return str(CURRENCY_META[ckey]["emoji"]) if ckey else ""


def currency_choices() -> list[tuple[str, str]]:
    """Danh sách ``(key, nhãn)`` đúng thứ tự 5 loại tiền để dựng Select."""
    return [(k, str(CURRENCY_META[k]["label"])) for k in ADMIN_CURRENCY_KEYS]


def managed_bot_ids() -> set[str]:
    """ID các bot của hệ thống đang đăng ký (loại khỏi danh sách nhận quà all)."""
    ids: set[str] = set()
    for char_key in ("char_1", "char_2", "cmd_bot"):
        client = get_bot_client(char_key)
        user = getattr(client, "user", None)
        uid = getattr(user, "id", None)
        if uid is not None:
            ids.add(str(uid))
    return ids


def _actor_name(actor: Any) -> str:
    return (
        getattr(actor, "display_name", None)
        or getattr(actor, "name", None)
        or str(getattr(actor, "id", ""))
    )


async def _write_audit(actor: Any, channel_id: Any, action: str, details: str, log_text: str) -> None:
    """Ghi audit_logs (SQLite) + gửi log về kênh Nhật Ký bot; lỗi log không được làm hỏng thao tác."""
    actor_id = str(getattr(actor, "id", "") or "")
    actor_name = _actor_name(actor)
    try:
        await asyncio.to_thread(log_admin_audit, actor_id, actor_name, str(channel_id or ""), action, details[:400])
    except (sqlite3.Error, OSError, ValueError, TypeError) as db_err:
        _log.info("%s", f"[ADMIN-AUDIT] Không ghi được audit_logs: {db_err}")
    try:
        await send_bot_log(log_text)
    except DISCORD_ERRORS + (AttributeError, RuntimeError) as send_err:
        _log.info("%s", f"[ADMIN-AUDIT] Không gửi được log BOT_LOG_CHANNEL_ID: {send_err}")


async def adjust_currency(
    actor: Any,
    target_id: str | int,
    target_name: str,
    currency_key: str,
    delta: int,
    reason: str = "",
    channel_id: Any = None,
) -> tuple[bool, str]:
    """Cộng/trừ một loại tiền cho một người; trả ``(ok, tin_nhắn_tiếng_việt)``."""
    ckey = normalize_currency(currency_key)
    if not ckey:
        return False, "⚠️ Loại tiền không hợp lệ. Hợp lệ: `np` (Ngân phiếu), `xu` (Xu), `vnk` (Văn ngọc khóa), `vnm` (Văn ngọc mây), `vnn` (Văn ngọc nạp)."
    try:
        d = int(delta)
    except (TypeError, ValueError):
        return False, "⚠️ Số lượng phải là số nguyên."
    if d == 0:
        return False, "⚠️ Số lượng điều chỉnh phải khác 0."
    if abs(d) > MAX_ADJUST_AMOUNT:
        return False, f"⚠️ Số lượng vượt trần **{MAX_ADJUST_AMOUNT:,}** mỗi lần."
    label = currency_label(ckey)
    icon = currency_icon(ckey)
    abbr = currency_abbr(ckey)
    tid = str(target_id).strip()
    if not tid:
        return False, "⚠️ Thiếu người nhận (user_id hoặc @mention)."
    tname = (target_name or tid).strip()[:80]
    note = (reason or "").strip()[:120] or ("Admin cộng " + label if d > 0 else "Admin trừ " + label)
    try:
        before, actual, after = await asyncio.to_thread(admin_adjust_currency, tid, tname, ckey, d, note)
    except (sqlite3.Error, ValueError, OSError) as db_err:
        _log.info("%s", f"[ADMIN-TIEN] Lỗi DB khi điều chỉnh {label} cho {tid}: {db_err}")
        return False, f"⚠️ Lỗi cơ sở dữ liệu khi điều chỉnh {label}: {db_err}"

    actor_name = _actor_name(actor)
    action_lbl = "cộng" if d > 0 else "trừ"
    sign_str = f"+{actual:,}" if actual >= 0 else f"{actual:,}"
    warn = ""
    if actual != d:
        warn = (
            f"\n⚠️ Chỉ thực hiện được **{sign_str}** vì số dư không đủ để trừ đúng **{abs(d):,}** "
            "(số dư không bao giờ âm)."
        )
    text = (
        f"🛡️ **Quản trị viên {actor_name}** đã **{action_lbl}** **{abs(actual):,} {icon} {label}** "
        f"cho **{tname}** (`{tid}`)\n"
        f"• Số dư: **{before:,}** → **{after:,} {label}** ({sign_str} {abbr})"
        f"{warn}\n"
        f"• Lý do: *{note}*"
    )
    await _write_audit(
        actor,
        channel_id,
        "ADMIN_ADD_CUR" if d > 0 else "ADMIN_SUB_CUR",
        f"target={tid} ({tname}) cur={ckey} before={before} actual={actual} after={after} reason={note}",
        (
            f"🛡️ **[ADMIN TIỀN TỆ — {action_lbl.upper()}]** {actor_name} (`{getattr(actor, 'id', '')}`)\n"
            f"• Đối tượng: **{tname}** (`{tid}`)\n"
            f"• Loại tiền: **{icon} {label}** ({abbr})\n"
            f"• Thay đổi: **{sign_str}** | Số dư: **{before:,} → {after:,}**\n"
            f"• Lý do: {note}"
        ),
    )
    return True, text


async def gift_all(
    actor: Any,
    currency_key: str,
    amount: int,
    reason: str = "",
    exclude_ids: Iterable[str | int] | None = None,
    channel_id: Any = None,
) -> tuple[bool, str]:
    """Phát miễn phí cho toàn bộ ví hợp lệ; trả ``(ok, tin_nhắn_thống_kê)``."""
    ckey = normalize_currency(currency_key)
    if not ckey:
        return False, "⚠️ Loại tiền không hợp lệ. Hợp lệ: `np`, `xu`, `vnk`, `vnm`, `vnn`."
    try:
        amt = int(amount)
    except (TypeError, ValueError):
        return False, "⚠️ Số lượng phải là số nguyên."
    if amt <= 0:
        return False, "⚠️ Số lượng phát phải lớn hơn 0."
    if amt > MAX_GIFT_AMOUNT:
        return False, f"⚠️ Số lượng vượt trần **{MAX_GIFT_AMOUNT:,}** mỗi ví."
    label = currency_label(ckey)
    icon = currency_icon(ckey)
    abbr = currency_abbr(ckey)
    note = (reason or "").strip()[:120] or "Tặng quà toàn server"
    excluded = set(managed_bot_ids())
    for extra in exclude_ids or ():
        tok = str(extra).strip()
        if tok:
            excluded.add(tok)
    try:
        recipients, total = await asyncio.to_thread(admin_gift_all, ckey, amt, note, excluded)
    except (sqlite3.Error, ValueError, OSError) as db_err:
        _log.info("%s", f"[ADMIN-QUALL] Lỗi DB khi phát {label}: {db_err}")
        return False, f"⚠️ Lỗi cơ sở dữ liệu khi phát {label}: {db_err}"

    actor_name = _actor_name(actor)
    if recipients <= 0:
        return False, "⚠️ Không có ví hợp lệ nào để phát (đã loại trừ bot và ID bị loại)."
    text = (
        f"🎁 **TẶNG QUÀ ALL — {icon} {label}** bởi **{actor_name}**\n"
        f"• Mỗi người nhận: **+{amt:,} {label}** ({abbr})\n"
        f"• Số người nhận: **{recipients:,}**\n"
        f"• Tổng đã phát: **{total:,} {icon} {label}**\n"
        f"• Lý do: *{note}*"
    )
    await _write_audit(
        actor,
        channel_id,
        "ADMIN_GIFT_ALL",
        f"cur={ckey} amount={amt} recipients={recipients} total={total} excluded={len(excluded)} reason={note}",
        (
            f"🎁 **[ADMIN TẶNG QUÀ ALL]** {actor_name} (`{getattr(actor, 'id', '')}`)\n"
            f"• Loại tiền: **{icon} {label}** ({abbr}) | Mỗi ví: **+{amt:,}**\n"
            f"• Số người nhận: **{recipients:,}** | Tổng phát: **{total:,}**\n"
            f"• Số dư mỗi ví: **trước → sau = +{amt:,} {label}** (cộng vào số dư hiện có)\n"
            f"• Lý do: {note}"
        ),
    )
    return True, text
