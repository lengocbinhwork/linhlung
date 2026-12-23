"""
job_ui.py — Trung Tâm Giới Thiệu Việc Làm tương tác 5 bước (đúng theo UI MingSengBot):
  Bước 1: Embed tổng quan 7 tập đoàn + Select Menu chọn công ty (`sjob`, `sjoblist`).
  Bước 2: Chi tiết công ty (ghi chú Giám Đốc, nhân viên, độ khắt khe, lương, điều kiện, nút Xin Việc / Quay Lại).
  Bước 3: Kiểm tra 5 điều kiện thật từ SQLite (cổ phần đối thủ, lịch sử 3 tháng, nghỉ 3 ngày, phí 15 Orbs, chỗ trống).
  Bước 4: Chọn thời hạn hợp đồng (10 ngày phạt 300 Orbs | 30 ngày phạt 150 Orbs).
  Bước 5: Xác nhận & Nộp Đơn (trừ 15 Orbs nguyên tử, lưu hợp đồng vào user_jobs).

Kèm lệnh `snghiviec` (tự động tính & trừ phạt Orbs nếu rời sớm trong thời hạn cam kết).
"""
from __future__ import annotations

import asyncio
import math
import random
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN, InvalidOperation
from typing import Any

try:
    import discord
except ImportError:  # pragma: no cover
    discord = None  # type: ignore[assignment]


def _to_dec(val: Any) -> Decimal:
    try:
        d = Decimal(str(val if val is not None else "0"))
        return d if d.is_finite() else Decimal("0")
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")


def _q2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

import economy.economy_plus as ep
from services.db_core import _DB_LOCK, _connect

APPLICATION_FEE_ORBS = 15
CONTRACT_OPTIONS: list[tuple[int, int]] = [
    (10, 300),  # 10 ngày, rời sớm phạt 300 Orbs
    (30, 150),  # 30 ngày, rời sớm phạt 150 Orbs
]

CORPORATIONS: dict[str, dict[str, Any]] = {
    "VAPH": {
        "job_cmd": "sjobdaomo",
        "salary_pct": 10,
        "emoji": "🏢",
        "name": "Tập Đoàn Đa Ngành Vạn Phát",
        "fee_orbs": 15,
        "probation_hours": 48,
        "work_cd_sec": 60,
        "contracts": [(10, 300), (30, 150)],
        "short_desc": "Chuyên đào khoáng sản (than, dầu, đá quý, ngọc, quặng...). Sản lượng khá, điều kiện xin việc khắt khe.",
        "director_note": "Hiện đang có thù với Chuỗi Nhà Hàng Sushi & Omakase, ai có cổ phần bên đó sẽ bị đuổi việc ngay lập tức!",
        "rival": "SUSI",
        "strict": True,
        "max_staff": 1000,
        "work_cmd": "swork",
        "work_cd": "1 phút",
        "orbs_per_hr": 10,
        "weekly_xu": 50_000,
        "weekly_kct": 2_300,
        "weekly_ticket": 5,
        "min_weekly_orbs": 1_100,
        "probation_orbs": 280,
        "job_desc": "Khai thác/Sản xuất khoáng sản (than, dầu, mỏ, đá quý, ngọc, quặng...). Nhận thưởng theo thâm niên & đóng góp.",
    },
    "SUSI": {
        "job_cmd": "sjobsushi",
        "salary_pct": 12,
        "emoji": "🍣",
        "name": "Chuỗi Nhà Hàng Sushi & Omakase Server",
        "fee_orbs": 10,
        "probation_hours": 24,
        "work_cd_sec": 60,
        "contracts": [(7, 100), (21, 60)],
        "short_desc": "Chuyên đánh bắt thủy hải sản (cá hồi...) để chế biến sashimi. Lương giờ cao, sản lượng yêu cầu lớn.",
        "director_note": "Cạnh tranh trực tiếp với Vạn Phát (VAPH)! Không tuyển cổ đông đang nắm giữ mã VAPH.",
        "rival": "VAPH",
        "strict": False,
        "max_staff": 2500,
        "work_cmd": "swork",
        "work_cd": "1 phút",
        "orbs_per_hr": 25,
        "weekly_xu": 0,
        "weekly_kct": 1_000,
        "weekly_ticket": 1,
        "min_weekly_orbs": 600,
        "probation_orbs": 150,
        "job_desc": "Đánh bắt & chế biến thủy hải sản tươi sống cho chuỗi nhà hàng trên toàn server.",
    },
    "NEXT": {
        "job_cmd": "sjobnext",
        "salary_pct": 12,
        "emoji": "💻",
        "name": "Công Ty Công Nghệ Tương Lai NEXT",
        "fee_orbs": 20,
        "probation_hours": 48,
        "work_cd_sec": 60,
        "contracts": [(10, 350), (30, 180)],
        "short_desc": "Chuyên phát triển phần mềm, R&D công nghệ cao. Lương cao, yêu cầu tư duy logic.",
        "director_note": "Ưu tiên kỹ sư chăm chỉ, làm đủ ca và không ngại nâng cấp hệ thống.",
        "rival": None,
        "strict": True,
        "max_staff": 800,
        "work_cmd": "swork",
        "work_cd": "1 phút",
        "orbs_per_hr": 50,
        "weekly_xu": 50_000,
        "weekly_kct": 500,
        "weekly_ticket": 5,
        "min_weekly_orbs": 950,
        "probation_orbs": 240,
        "job_desc": "Lập trình, bảo trì máy chủ và nghiên cứu công nghệ mới cho hệ sinh thái Linh Lung.",
    },
    "ECOS": {
        "job_cmd": "sjobecos",
        "salary_pct": 10,
        "emoji": "🌱",
        "name": "Công Ty Nông Nghiệp & Sinh Thái Xanh An Nhiên",
        "fee_orbs": 5,
        "probation_hours": 24,
        "work_cd_sec": 60,
        "contracts": [(7, 80), (21, 40)],
        "short_desc": "Chuyên canh tác nông nghiệp hữu cơ, thu hoạch nông sản sạch và phát triển sinh thái.",
        "director_note": "Môi trường làm việc thân thiện, hoàn toàn trung lập, phù hợp người mới.",
        "rival": None,
        "strict": False,
        "max_staff": 2000,
        "work_cmd": "swork",
        "work_cd": "1 phút",
        "orbs_per_hr": 15,
        "weekly_xu": 20_000,
        "weekly_kct": 800,
        "weekly_ticket": 2,
        "min_weekly_orbs": 500,
        "probation_orbs": 120,
        "job_desc": "Chăm sóc nông trại, thu hoạch nông sản hữu cơ và bảo vệ môi trường xanh.",
    },
    "LOGX": {
        "job_cmd": "sjoblogx",
        "salary_pct": 12,
        "emoji": "🚚",
        "name": "Tập Đoàn Vận Tải & Lô-gi-stíc Toàn Cầu",
        "fee_orbs": 10,
        "probation_hours": 24,
        "work_cd_sec": 60,
        "contracts": [(7, 120), (21, 60)],
        "short_desc": "Chuyên vận chuyển hàng hóa, phân phối kho bãi toàn quốc. Lương ổn định, công việc nhẹ nhàng.",
        "director_note": "Giao hàng đúng hẹn là uy tín số một tại LOGX!",
        "rival": None,
        "strict": False,
        "max_staff": 1800,
        "work_cmd": "swork",
        "work_cd": "1 phút",
        "orbs_per_hr": 90,
        "weekly_xu": 30_000,
        "weekly_kct": 1_200,
        "weekly_ticket": 3,
        "min_weekly_orbs": 700,
        "probation_orbs": 180,
        "job_desc": "Điều phối đơn hàng, vận hành kho bãi và giao vận xuyên lục địa.",
    },
    "MEDX": {
        "job_cmd": "sjobmedx",
        "salary_pct": 15,
        "emoji": "🏥",
        "name": "Viện Nghiên Cứu Dược Phẩm & Y Tế Cao Cấp",
        "fee_orbs": 25,
        "probation_hours": 72,
        "work_cd_sec": 60,
        "contracts": [(14, 450), (30, 250)],
        "short_desc": "Chuyên chế tạo dược phẩm, vắc-xin và thiết bị y tế. Thời gian hồi lâu, phần thưởng cực cao.",
        "director_note": "Mọi quy trình nghiên cứu đều phải tuân thủ chuẩn an toàn sinh học cao nhất.",
        "rival": None,
        "strict": True,
        "max_staff": 500,
        "work_cmd": "swork",
        "work_cd": "1 phút",
        "orbs_per_hr": 200,
        "weekly_xu": 80_000,
        "weekly_kct": 3_000,
        "weekly_ticket": 8,
        "min_weekly_orbs": 1_300,
        "probation_orbs": 320,
        "job_desc": "Nghiên cứu dược liệu, bào chế thuốc và phát triển thiết bị y tế hiện đại.",
    },
    "WOOD": {
        "job_cmd": "sjobwood",
        "salary_pct": 15,
        "emoji": "🪵",
        "name": "Công Xưởng Cơ Khí & Công Cụ Lâm Nghiệp",
        "fee_orbs": 30,
        "probation_hours": 72,
        "work_cd_sec": 60,
        "contracts": [(14, 500), (30, 280)],
        "short_desc": "Chuyên nung thép, rèn lưỡi và chế tác Rìu Chặt Cây cung ứng cho toàn bộ Shop Server.",
        "director_note": "Chỉ tuyển thợ rèn và tiều phu bền bỉ, chịu được cường độ làm việc cao.",
        "rival": None,
        "strict": True,
        "max_staff": 600,
        "work_cmd": "swork",
        "work_cd": "1 phút",
        "orbs_per_hr": 240,
        "weekly_xu": 85_000,
        "weekly_kct": 3_200,
        "weekly_ticket": 8,
        "min_weekly_orbs": 1_400,
        "probation_orbs": 350,
        "job_desc": "Luyện thép, rèn công cụ và cung ứng gỗ chất lượng cao cho cửa hàng.",
    },
}


# ==============================================================================
# 1. TRUY VẤN ĐIỀU KIỆN & NỘP ĐƠN / NGHỈ VIỆC (SQLITE)
# ==============================================================================
def get_company_headcount(code: str) -> int:
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM user_jobs WHERE company = ?", (code.upper(),)).fetchone()
            return int(row["c"]) if row else 0


def check_application_eligibility(uid: str, code: str) -> tuple[bool, list[tuple[bool, str]], int]:
    """Kiểm tra 5 điều kiện xin việc từ SQLite. Trả (đủ_hết, checklist, số_nhân_viên_hiện_tại)."""
    c = code.upper()
    info = CORPORATIONS[c]
    rival = info.get("rival")
    now_t = time.time()

    with _DB_LOCK:
        with _connect() as conn:
            ep._ensure_wallet_locked(conn, str(uid), "")
            w = conn.execute("SELECT orbs FROM economy_wallets WHERE discord_id = ?", (str(uid),)).fetchone()
            orbs = int(w["orbs"]) if w else 0
            staff = int(conn.execute("SELECT COUNT(*) AS c FROM user_jobs WHERE company = ?", (c,)).fetchone()["c"])
            jrow = conn.execute("SELECT * FROM user_jobs WHERE discord_id = ?", (str(uid),)).fetchone()

            rival_qty = 0
            if rival:
                sr = conn.execute(
                    "SELECT qty FROM stock_holdings WHERE discord_id = ? AND symbol = ?",
                    (str(uid), rival),
                ).fetchone()
                rival_qty = int(sr["qty"]) if sr else 0

    checks: list[tuple[bool, str]] = []
    if rival:
        rname = CORPORATIONS[rival]["name"]
        checks.append((rival_qty == 0, f"Không sở hữu cổ phần của **{rname}** (`{rival}`)"))
        worked_rival_recently = bool(
            jrow
            and str(jrow["last_company"] or "") == rival
            and (now_t - float(jrow["left_ts"] or 0.0)) < 90 * 86400
        )
        checks.append((not worked_rival_recently, f"Chưa từng làm việc cho **{rname}** trong 3 tháng gần nhất"))

    left_same_recently = bool(
        jrow
        and str(jrow["last_company"] or "") == c
        and not jrow["company"]
        and (now_t - float(jrow["left_ts"] or 0.0)) < 3 * 86400
    )
    checks.append((not left_same_recently, "Chưa từng nghỉ việc tại công ty này trong 3 ngày gần đây"))
    fee = int(info.get("fee_orbs", APPLICATION_FEE_ORBS))
    checks.append((orbs >= fee, f"Đủ **{fee} {ep.ORBS_ICON} Orbs** để nộp đơn xin việc *(hiện có {orbs:,})*"))
    checks.append((staff < info["max_staff"], f"Công ty còn chỗ trống (`{staff:,}/{info['max_staff']:,}`)"))

    all_ok = all(flag for flag, _ in checks)
    return all_ok, checks, staff


def submit_job_application(uid: str, uname: str, code: str, contract_days: int, penalty_orbs: int) -> tuple[bool, str]:
    c = code.upper()
    if c not in CORPORATIONS:
        return False, "Công ty không hợp lệ."
    all_ok, checks, _ = check_application_eligibility(uid, c)
    if not all_ok:
        failed = [txt for ok, txt in checks if not ok]
        return False, "❌ Bạn chưa đủ điều kiện xin việc:\n• " + "\n• ".join(failed)
    fee = int(CORPORATIONS[c].get("fee_orbs", APPLICATION_FEE_ORBS))
    ok_fee, rem_orbs = ep.atomic_spend_currency(uid, uname, "orbs", fee)
    if not ok_fee:
        return False, f"⚠️ Không đủ **{fee} {ep.ORBS_ICON} Orbs** để nộp đơn (hiện có **{rem_orbs}** Orbs)."

    now_t = time.time()
    now_s = ep._now_iso()
    with _DB_LOCK:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO user_jobs (discord_id, company, position_idx, shifts, xp, updated_at, contract_days, penalty_orbs, joined_ts, left_ts, last_company, weekly_orbs, status, total_orbs, probation_orbs, total_salary_orbs, unpaid_salary_orbs, week_key) "
                "VALUES (?, ?, 0, 0, 0, ?, ?, ?, ?, 0.0, '', 0, 'probation', 0.0, 0.0, 0.0, 0.0, ?) "
                "ON CONFLICT(discord_id) DO UPDATE SET company = excluded.company, position_idx = 0, shifts = 0, xp = 0, updated_at = excluded.updated_at, "
                "contract_days = excluded.contract_days, penalty_orbs = excluded.penalty_orbs, joined_ts = excluded.joined_ts, weekly_orbs = 0, "
                "status = 'probation', total_orbs = 0.0, probation_orbs = 0.0, total_salary_orbs = 0.0, unpaid_salary_orbs = 0.0, week_key = excluded.week_key",
                (str(uid), c, now_s, int(contract_days), int(penalty_orbs), now_t, _current_week_key()),
            )
            conn.execute(
                "INSERT INTO job_activity_logs (discord_id, company, action, orbs_delta, salary_delta, note, created_ts) VALUES (?, ?, 'join', 0, 0, ?, ?)",
                (str(uid), c, f"Hợp đồng {int(contract_days)} ngày/sản phẩm", now_t),
            )
    return True, f"✅ Đơn xin việc của bạn tại **{CORPORATIONS[c]['name']}** đã được nộp thành công!"


def resign_job(uid: str, uname: str) -> tuple[bool, str]:
    uid_s = str(uid)
    now_t = time.time()
    now_s = ep._now_iso()
    with _DB_LOCK:
        with _connect() as conn:
            ep._ensure_wallet_locked(conn, uid_s, uname)
            row = conn.execute("SELECT * FROM user_jobs WHERE discord_id = ?", (uid_s,)).fetchone()
            if not row or not row["company"] or str(row["company"]) not in CORPORATIONS:
                return False, "💼 Bạn hiện không làm việc tại công ty nào."
            comp = str(row["company"])
            c_days = int(row["contract_days"] or 10)
            pen = int(row["penalty_orbs"] or 0)
            joined = float(row["joined_ts"] or 0.0)
            early = joined > 0 and (now_t - joined) < c_days * 86400
            raw_unpaid_dec = _to_dec(row["unpaid_salary_orbs"])
            paid_out = int(raw_unpaid_dec.to_integral_value(rounding=ROUND_DOWN)) if raw_unpaid_dec >= Decimal("1") else 0
            penalty_applied = pen if (early and pen > 0) else 0

            net_delta = paid_out - penalty_applied
            if net_delta != 0:
                conn.execute(
                    "UPDATE economy_wallets SET orbs = MAX(0, orbs + ?), updated_at = ? WHERE discord_id = ?",
                    (net_delta, now_s, uid_s),
                )
            w_row = conn.execute("SELECT orbs FROM economy_wallets WHERE discord_id = ?", (uid_s,)).fetchone()
            left_orbs = int(w_row["orbs"]) if w_row else 0

            conn.execute(
                """
                UPDATE user_jobs
                SET company = '', last_company = ?, left_ts = ?, status = 'probation',
                    total_orbs = 0.0, probation_orbs = 0.0, total_salary_orbs = 0.0,
                    unpaid_salary_orbs = 0.0, weekly_orbs = 0, shifts = 0, updated_at = ?
                WHERE discord_id = ?
                """,
                (comp, now_t, now_s, uid_s),
            )
            conn.execute(
                "INSERT INTO job_activity_logs (discord_id, company, action, orbs_delta, salary_delta, note, created_ts) VALUES (?, ?, 'quit', 0, ?, ?, ?)",
                (uid_s, comp, float(paid_out), f"Nghỉ việc (phạt {penalty_applied} Orbs, tất toán +{paid_out} Orbs)", now_t),
            )
    parts = []
    if paid_out > 0:
        parts.append(f"• Tất toán lương chưa rút: **+{paid_out:,} {ep.ORBS_ICON} Orbs**.")
    if penalty_applied > 0:
        parts.append(f"• Phạt vi phạm hợp đồng: **-{penalty_applied} {ep.ORBS_ICON} Orbs** (còn **{left_orbs:,} Orbs**).")
        return True, (
            f"🚪 **{uname}** đã rời **{CORPORATIONS[comp]['name']}** trước hạn hợp đồng **{c_days} ngày**.\n"
            + "\n".join(parts)
        )
    tail = ("\n" + "\n".join(parts)) if parts else ""
    return True, f"🚪 **{uname}** đã nghỉ việc tại **{CORPORATIONS[comp]['name']}** (không bị phạt).{tail}"

# ==============================================================================
# 2. EMBED BUILDERS (5 BƯỚC GIỐNG ẢNH MINGSEGBOT)
# ==============================================================================
def _weekly_pay_inline(info: dict[str, Any]) -> str:
    parts = []
    if info["weekly_xu"] > 0:
        parts.append(f"+{info['weekly_xu']:,} {ep.COIN_ICON}")
    if info["weekly_kct"] > 0:
        parts.append(f"+{info['weekly_kct']:,} {ep.KCT_ICON}")
    if info["weekly_ticket"] > 0:
        parts.append(f"+{info['weekly_ticket']:,} {ep.TICKET_ICON}")
    tail = f" ({' '.join(parts)}/tuần)" if parts else ""
    return f"**{info['orbs_per_hr']} Orbs/giờ**{tail}"


def build_job_hub_embed():
    if discord is None:
        return None
    lines = []
    for info in CORPORATIONS.values():
        strict_txt = "🔴 Khắt khe" if info["strict"] else "🟢 Dễ hơn"
        lines.append(
            f"{info['emoji']} **{info['name']}**\n"
            f"{info['short_desc']}\n"
            f"Độ khắt khe: {strict_txt} • Tối đa **{info['max_staff']:,}** nhân viên\n"
            f"Lương TB: {_weekly_pay_inline(info)}"
        )
    embed = discord.Embed(
        title="💼 TRUNG TÂM GIỚI THIỆU VIỆC LÀM",
        description=(
            "Chọn một công ty bên dưới để xem chi tiết và nộp đơn xin việc! "
            "*(Lưu ý: làm đủ 7 ngày rồi mới có thể rút lương.)*\n\n"
            + "\n\n".join(lines)
        ),
        color=0xF59E0B,
    )
    embed.set_footer(text="Bấm vào menu bên dưới để chọn công ty")
    return embed


def build_company_detail_embed(code: str, staff_count: int):
    if discord is None:
        return None
    info = CORPORATIONS[code]
    strict_txt = "🔴 Khắt khe" if info["strict"] else "🟢 Dễ hơn"
    benefits = [f"• Trung bình **{info['orbs_per_hr']} {ep.ORBS_ICON} Orbs/giờ** làm việc (theo sản lượng)"]
    if info["weekly_kct"]:
        benefits.append(f"• **{info['weekly_kct']:,} {ep.KCT_ICON} KCT** cố định/tuần")
    if info["weekly_ticket"]:
        benefits.append(f"• **{info['weekly_ticket']:,} {ep.TICKET_ICON} Ticket** cố định/tuần")
    if info["weekly_xu"]:
        benefits.append(f"• **{info['weekly_xu']:,} {ep.COIN_ICON} Xu** cố định/tuần")
    benefits.append("• Có lương thưởng vào các dịp đặc biệt")

    desc = (
        f"📝 *Ghi chú của Giám Đốc:*\n\"{info['director_note']}\"\n\n"
        f"👥 **Nhân Viên:** `{staff_count:,} / {info['max_staff']:,}`\n"
        f"⚖️ **Độ Khắt Khe:** {strict_txt}\n"
        f"⏱️ **Lệnh Làm Việc:** `{info['work_cmd']}` (CD {info['work_cd']})\n\n"
        f"💰 **Quyền Lợi & Lương**\n" + "\n".join(benefits) + "\n\n"
        f"📋 **Điều Kiện Chung**\n"
        f"• Yêu cầu sản lượng tối thiểu: **{info['min_weekly_orbs']:,} Orbs/tuần**\n"
        f"• Nộp **{info['fee_orbs']} Orbs** phí nộp đơn xin việc\n"
        f"• Thử việc **{info['probation_hours']}h không lương**, cần đạt **{info['probation_orbs']} Orbs** trong thời gian đó\n\n"
        f"🛠️ **Công Việc**\n{info['job_desc']}\n\n"
        "Bấm **\"Xin Việc\"** bên dưới để nộp đơn ứng tuyển"
    )
    return discord.Embed(title=f"{info['emoji']} {info['name']} ({code})", description=desc, color=0x5865F2)


def build_eligibility_embed(uname: str, code: str, checks: list[tuple[bool, str]], all_ok: bool):
    if discord is None:
        return None
    info = CORPORATIONS[code]
    clines = "\n".join(f"{'✅' if ok else '❌'} {txt}" for ok, txt in checks)
    return discord.Embed(
        title=f"📄 JOB APPLICATION - {info['name']}",
        description=(
            f"👤 Ứng viên: **{uname}**\n\n"
            f"**Điều Kiện Yêu Cầu**\n{clines}\n\n"
            "Nút \"Tiếp Theo\" chỉ sáng khi bạn đủ tất cả điều kiện trên"
        ),
        color=0x22C55E if all_ok else 0xEF4444,
    )


def build_contract_embed(code: str):
    if discord is None:
        return None
    info = CORPORATIONS[code]
    opts = "\n".join(f"📅 **{d} ngày**\nRời sớm trong {d} ngày đầu: phạt **{p} Orbs**" for d, p in info.get("contracts", CONTRACT_OPTIONS))
    return discord.Embed(
        title=f"📄 Chọn Thời Hạn/Mốc Hợp Đồng - {info['name']}",
        description=(
            "Hãy chọn mốc hợp đồng cam kết làm việc. Nếu **tự nghỉ việc hoặc bị đuổi việc** trước khi hoàn thành "
            "thời hạn/chỉ tiêu, bạn sẽ bị **phạt Orbs**.\n\n" + opts
        ),
        color=0x5865F2,
    )


def build_confirm_embed(uname: str, code: str, days: int, penalty: int):
    if discord is None:
        return None
    info = CORPORATIONS[code]
    return discord.Embed(
        title=f"🔎 Xác Nhận Đơn Xin Việc - {info['name']}",
        description=(
            f"👤 Ứng viên: **{uname}**\n"
            f"📅 Thời hạn hợp đồng tối thiểu: **{days} ngày**\n"
            f"💸 Phí nộp đơn: **{info['fee_orbs']} Orbs**\n\n"
            f"⚠️ *Lưu ý:* Nếu bạn tự nghỉ việc hoặc bị đuổi việc trong thời hạn cam kết, bạn sẽ bị trừ **{penalty} Orbs** "
            "theo mức phạt tương ứng. Bấm **Nộp Đơn** để hoàn tất."
        ),
        color=0xF59E0B,
    )


# ==============================================================================
# 3. DISCORD UI VIEWS (5 BƯỚC)
# ==============================================================================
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
                    label=f"{days} ngày (phạt {pen} Orbs)",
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



_VN_TZ = timezone(timedelta(hours=7))

JOB_CMD_TO_CODE: dict[str, str] = {info["job_cmd"]: code for code, info in CORPORATIONS.items()}

COMPANY_JOB_LOOT: dict[str, list[dict[str, Any]]] = {
    "VAPH": [
        {"verb": "Đào được", "emoji": "🟠", "name": "Mỏ Đồng", "min_q": 2, "max_q": 5, "u_min": 0.4, "u_max": 0.65, "w": 38},
        {"verb": "Đào được", "emoji": "⚪", "name": "Quặng Sắt", "min_q": 1, "max_q": 4, "u_min": 0.7, "u_max": 1.1, "w": 30},
        {"verb": "Khai thác", "emoji": "🟡", "name": "Quặng Vàng", "min_q": 1, "max_q": 2, "u_min": 1.4, "u_max": 2.2, "w": 18},
        {"verb": "Trúng mạch", "emoji": "💎", "name": "Tinh Thể Xanh", "min_q": 1, "max_q": 2, "u_min": 2.4, "u_max": 3.5, "w": 10},
        {"verb": "Tìm thấy", "emoji": "🔥", "name": "Hồng Ngọc Cổ", "min_q": 1, "max_q": 1, "u_min": 4.5, "u_max": 6.5, "w": 4},
    ],
    "SUSI": [
        {"verb": "Cuộn xong", "emoji": "🍣", "name": "Set Sushi Cá Hồi", "min_q": 2, "max_q": 4, "u_min": 0.45, "u_max": 0.75, "w": 36},
        {"verb": "Phục vụ", "emoji": "🍱", "name": "Hộp Bento Cao Cấp", "min_q": 1, "max_q": 3, "u_min": 0.75, "u_max": 1.2, "w": 28},
        {"verb": "Hoàn thành", "emoji": "🥢", "name": "Bàn Omakase VIP", "min_q": 1, "max_q": 2, "u_min": 1.5, "u_max": 2.3, "w": 20},
        {"verb": "Chế biến", "emoji": "🐟", "name": "Cá Ngừ Vây Xanh", "min_q": 1, "max_q": 2, "u_min": 2.3, "u_max": 3.3, "w": 11},
        {"verb": "Nhận tip", "emoji": "👑", "name": "Thực Khách Hoàng Gia", "min_q": 1, "max_q": 1, "u_min": 4.0, "u_max": 5.8, "w": 5},
    ],
    "NEXT": [
        {"verb": "Vá xong", "emoji": "🐛", "name": "Bug Hệ Thống", "min_q": 2, "max_q": 4, "u_min": 0.5, "u_max": 0.85, "w": 35},
        {"verb": "Triển khai", "emoji": "⚡", "name": "API Microservice", "min_q": 1, "max_q": 3, "u_min": 0.9, "u_max": 1.4, "w": 29},
        {"verb": "Huấn luyện", "emoji": "🤖", "name": "Mô Hình AI Mini", "min_q": 1, "max_q": 2, "u_min": 1.6, "u_max": 2.6, "w": 20},
        {"verb": "Tối ưu", "emoji": "🧠", "name": "Cụm Server Cloud", "min_q": 1, "max_q": 2, "u_min": 2.5, "u_max": 3.8, "w": 11},
        {"verb": "Phát hành", "emoji": "🚀", "name": "Bản Cập Nhật Lớn", "min_q": 1, "max_q": 1, "u_min": 4.8, "u_max": 7.0, "w": 5},
    ],
    "ECOS": [
        {"verb": "Thu hoạch", "emoji": "🥬", "name": "Rau Hữu Cơ", "min_q": 2, "max_q": 5, "u_min": 0.35, "u_max": 0.6, "w": 38},
        {"verb": "Chăm sóc", "emoji": "🌻", "name": "Vườn Hoa Hướng Dương", "min_q": 1, "max_q": 4, "u_min": 0.6, "u_max": 0.95, "w": 30},
        {"verb": "Thu gom", "emoji": "🍯", "name": "Mật Ong Rừng", "min_q": 1, "max_q": 2, "u_min": 1.3, "u_max": 2.0, "w": 18},
        {"verb": "Ươm giống", "emoji": "🌱", "name": "Mầm Cây Quý", "min_q": 1, "max_q": 2, "u_min": 2.0, "u_max": 3.0, "w": 10},
        {"verb": "Xuất khẩu", "emoji": "🍇", "name": "Lô Trái Cây Sạch", "min_q": 1, "max_q": 1, "u_min": 3.8, "u_max": 5.2, "w": 4},
    ],
    "LOGX": [
        {"verb": "Giao xong", "emoji": "📦", "name": "Kiện Hàng Nội Thành", "min_q": 2, "max_q": 5, "u_min": 0.4, "u_max": 0.7, "w": 36},
        {"verb": "Điều phối", "emoji": "🚚", "name": "Chuyến Xe Liên Tỉnh", "min_q": 1, "max_q": 3, "u_min": 0.8, "u_max": 1.25, "w": 30},
        {"verb": "Thông quan", "emoji": "🚢", "name": "Container Xuất Khẩu", "min_q": 1, "max_q": 2, "u_min": 1.5, "u_max": 2.4, "w": 19},
        {"verb": "Chuyển phát", "emoji": "✈️", "name": "Hàng Không Tốc Hành", "min_q": 1, "max_q": 2, "u_min": 2.4, "u_max": 3.4, "w": 10},
        {"verb": "Hoàn tất", "emoji": "🌐", "name": "Hợp Đồng Quốc Tế", "min_q": 1, "max_q": 1, "u_min": 4.2, "u_max": 6.2, "w": 5},
    ],
    "MEDX": [
        {"verb": "Pha chế", "emoji": "💊", "name": "Thuốc Kháng Viêm", "min_q": 2, "max_q": 4, "u_min": 0.6, "u_max": 0.95, "w": 35},
        {"verb": "Phân tích", "emoji": "🧪", "name": "Mẫu Sinh Hóa", "min_q": 1, "max_q": 3, "u_min": 1.0, "u_max": 1.6, "w": 28},
        {"verb": "Kiểm định", "emoji": "🔬", "name": "Huyết Thanh Mới", "min_q": 1, "max_q": 2, "u_min": 1.9, "u_max": 2.9, "w": 20},
        {"verb": "Nghiên cứu", "emoji": "🧬", "name": "Chuỗi Gen Hiếm", "min_q": 1, "max_q": 2, "u_min": 2.9, "u_max": 4.2, "w": 12},
        {"verb": "Công bố", "emoji": "🏥", "name": "Bằng Sáng Chế Y Khoa", "min_q": 1, "max_q": 1, "u_min": 5.5, "u_max": 8.0, "w": 5},
    ],
    "WOOD": [
        {"verb": "Gia công", "emoji": "🪓", "name": "Lưỡi Rìu Thép", "min_q": 2, "max_q": 4, "u_min": 0.6, "u_max": 1.0, "w": 35},
        {"verb": "Lắp ráp", "emoji": "⚙️", "name": "Bánh Răng Cơ Khí", "min_q": 1, "max_q": 3, "u_min": 1.1, "u_max": 1.7, "w": 29},
        {"verb": "Rèn đúc", "emoji": "🪵", "name": "Máy Cưa Công Nghiệp", "min_q": 1, "max_q": 2, "u_min": 2.0, "u_max": 3.0, "w": 20},
        {"verb": "Chế tạo", "emoji": "🛠️", "name": "Bộ Dụng Cụ Hạng Nặng", "min_q": 1, "max_q": 2, "u_min": 3.0, "u_max": 4.4, "w": 11},
        {"verb": "Bàn giao", "emoji": "🏗️", "name": "Dây Chuyền Tự Động", "min_q": 1, "max_q": 1, "u_min": 5.8, "u_max": 8.2, "w": 5},
    ],
}


def _current_week_key() -> str:
    now = datetime.now(_VN_TZ)
    y, w, _ = now.isocalendar()
    return f"{y}-W{w:02d}"


def _fmt_vn_date_from_ts(ts: float) -> str:
    dt = datetime.fromtimestamp(ts if ts > 0 else time.time(), _VN_TZ)
    return f"{dt.day} tháng {dt.month} năm {dt.year}"


def _fmt_rel_time(ts: float) -> str:
    diff = max(0, int(time.time() - float(ts or 0.0)))
    if diff < 60:
        return "vừa xong"
    if diff < 3600:
        return f"{diff // 60} phút trước"
    if diff < 86400:
        return f"{diff // 3600} giờ trước"
    return f"{diff // 86400} ngày trước"


def do_company_job(uid: str, uname: str, requested_cmd: str = "") -> tuple[bool, str]:
    uid_s = str(uid)
    now_t = time.time()
    wk = _current_week_key()
    with _DB_LOCK:
        with _connect() as conn:
            ep._ensure_wallet_locked(conn, uid_s, uname)
            row = conn.execute("SELECT * FROM user_jobs WHERE discord_id = ?", (uid_s,)).fetchone()
            if not row or not row["company"] or str(row["company"]) not in CORPORATIONS:
                return False, "💼 Bạn chưa làm việc tại công ty nào! Gõ `sjob` để xem 7 tập đoàn & nộp đơn nhé."
            code = str(row["company"])
            info = CORPORATIONS[code]
            expected_cmd = info["job_cmd"]
            if requested_cmd and requested_cmd in JOB_CMD_TO_CODE and requested_cmd != expected_cmd:
                return False, (
                    f"⚠️ Bạn đang làm tại **{info['name']}** (`{code}`). "
                    f"Vui lòng dùng lệnh **`{expected_cmd}`** để làm việc!"
                )
            cd_sec = float(info.get("work_cd_sec", 60))
            wait = ep._try_cooldown_locked(conn, uid_s, f"job_{code}", cd_sec)
            if wait > 0:
                return False, f"⏳ **{uname or 'Bạn'}** đang nghỉ giữa ca tại **{code}**, thử lại sau **{ep._fmt_wait(wait)}**."

            loot_pool = COMPANY_JOB_LOOT[code]
            picked = random.choices(loot_pool, weights=[x["w"] for x in loot_pool], k=1)[0]
            qty = random.randint(int(picked["min_q"]), int(picked["max_q"]))
            unit_v = _to_dec(random.uniform(float(picked["u_min"]), float(picked["u_max"])))
            orbs_val_dec = _q2(Decimal(qty) * unit_v)
            orbs_val = float(orbs_val_dec)

            prev_wk = str(row["week_key"] or "")
            prev_weekly_dec = _to_dec(row["weekly_orbs"]) if prev_wk == wk else Decimal("0")
            new_weekly = float(_q2(prev_weekly_dec + orbs_val_dec))
            new_total = float(_q2(_to_dec(row["total_orbs"]) + orbs_val_dec))
            new_prob_dec = _q2(_to_dec(row["probation_orbs"]) + orbs_val_dec)
            new_prob = float(new_prob_dec)
            status = str(row["status"] or "probation")
            sal_pct = int(info.get("salary_pct", 10))
            sal_earned_dec = Decimal("0")
            promoted = False

            if status == "probation":
                if new_prob_dec >= _to_dec(info["probation_orbs"]):
                    status = "active"
                    promoted = True
                    conn.execute(
                        "INSERT INTO job_activity_logs (discord_id, company, action, orbs_delta, salary_delta, note, created_ts) VALUES (?, ?, 'promote', ?, 0, ?, ?)",
                        (uid_s, code, orbs_val, "Hoàn thành thử việc → Chính thức!", now_t),
                    )
            else:
                sal_earned_dec = _q2(orbs_val_dec * Decimal(sal_pct) / Decimal("100"))

            sal_earned = float(sal_earned_dec)
            new_unpaid = float(_q2(_to_dec(row["unpaid_salary_orbs"]) + sal_earned_dec))
            new_tot_sal = float(_q2(_to_dec(row["total_salary_orbs"]) + sal_earned_dec))
            new_shifts = int(row["shifts"] or 0) + 1
            conn.execute(
                """
                UPDATE user_jobs
                SET status = ?, total_orbs = ?, probation_orbs = ?, weekly_orbs = ?, week_key = ?,
                    total_salary_orbs = ?, unpaid_salary_orbs = ?, shifts = ?, updated_at = ?
                WHERE discord_id = ?
                """,
                (status, new_total, new_prob, new_weekly, wk, new_tot_sal, new_unpaid, new_shifts, ep._now_iso(), uid_s),
            )
            conn.execute(
                "INSERT INTO job_activity_logs (discord_id, company, action, orbs_delta, salary_delta, note, created_ts) VALUES (?, ?, 'work', ?, ?, ?, ?)",
                (uid_s, code, orbs_val, sal_earned, f"{picked['verb']} {qty}x {picked['name']} ({orbs_val:.2f} Orbs)", now_t),
            )

    who = f"<@{uid_s}>" if uid_s.isdigit() else f"**{uname}**"
    if promoted:
        return True, (
            f"{info['emoji']} {who} vừa {picked['verb']} **{qty}x {picked['emoji']} {picked['name']}**, "
            f"trị giá **{orbs_val:.2f} {ep.ORBS_ICON}**!\n"
            f"🎉 **HOÀN THÀNH THỬ VIỆC!** Bạn đã chính thức trở thành nhân viên **{info['name']}** (`{code}`) — "
            f"từ ca sau nhận **{sal_pct}%** lương Orbs!"
        )
    if status == "probation":
        return True, (
            f"{info['emoji']} {who} vừa {picked['verb']} **{qty}x {picked['emoji']} {picked['name']}**, "
            f"trị giá **{orbs_val:.2f} {ep.ORBS_ICON}** sản lượng thử việc! "
            f"*(Đang thử việc: **{new_prob:.1f}/{info['probation_orbs']} Orbs** — chưa có lương)*"
        )
    return True, (
        f"{info['emoji']} {who} vừa {picked['verb']} **{qty}x {picked['emoji']} {picked['name']}**, "
        f"trị giá **{orbs_val:.2f} {ep.ORBS_ICON}**! "
        f"Lương **+{sal_earned:.2f} {ep.ORBS_ICON}** ({sal_pct}%) • Chưa rút: **{new_unpaid:.2f} {ep.ORBS_ICON}**."
    )


def withdraw_job_salary(uid: str, uname: str) -> tuple[bool, str]:
    uid_s = str(uid)
    now_t = time.time()
    with _DB_LOCK:
        with _connect() as conn:
            ep._ensure_wallet_locked(conn, uid_s, uname)
            row = conn.execute("SELECT * FROM user_jobs WHERE discord_id = ?", (uid_s,)).fetchone()
            if not row or not row["company"] or str(row["company"]) not in CORPORATIONS:
                return False, "💼 Bạn hiện không làm việc tại công ty nào."
            unpaid_dec = _to_dec(row["unpaid_salary_orbs"])
            if unpaid_dec < Decimal("0"):
                unpaid_dec = Decimal("0")
                conn.execute("UPDATE user_jobs SET unpaid_salary_orbs = 0.0, updated_at = ? WHERE discord_id = ?", (ep._now_iso(), uid_s))
            unpaid = float(unpaid_dec)
            payout = int(unpaid_dec.to_integral_value(rounding=ROUND_DOWN))
            if payout <= 0:
                return False, f"ℹ️ Lương chưa rút hiện tại là **{unpaid:.2f} {ep.ORBS_ICON} Orbs** (cần tối thiểu **1 Orbs** để rút)."
            rem = float(_q2(unpaid_dec - Decimal(payout)))
            code = str(row["company"])
            conn.execute("UPDATE user_jobs SET unpaid_salary_orbs = ?, updated_at = ? WHERE discord_id = ?", (rem, ep._now_iso(), uid_s))
            conn.execute("UPDATE economy_wallets SET orbs = orbs + ?, updated_at = ? WHERE discord_id = ?", (payout, ep._now_iso(), uid_s))
            w_row = conn.execute("SELECT orbs FROM economy_wallets WHERE discord_id = ?", (uid_s,)).fetchone()
            new_orbs = int(w_row["orbs"]) if w_row else payout
            conn.execute(
                "INSERT INTO job_activity_logs (discord_id, company, action, orbs_delta, salary_delta, note, created_ts) VALUES (?, ?, 'withdraw', 0, ?, ?, ?)",
                (uid_s, code, float(payout), f"Rút lương +{payout:,} Orbs", now_t),
            )
    return True, (
        f"💵 **{uname}** đã rút **+{payout:,} {ep.ORBS_ICON} Orbs** lương từ **{CORPORATIONS[code]['name']}**! "
        f"Ví Orbs hiện tại: **{new_orbs:,} Orbs** *(dư lẻ giữ lại: {rem:.2f} Orbs)*."
    )


def build_employee_home_embed(uid: str, uname: str):
    uid_s = str(uid)
    now_t = time.time()
    wk = _current_week_key()
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute("SELECT * FROM user_jobs WHERE discord_id = ?", (uid_s,)).fetchone()
            if not row or not row["company"] or str(row["company"]) not in CORPORATIONS:
                return None, False
            code = str(row["company"])
            info = CORPORATIONS[code]
            staff = int(conn.execute("SELECT COUNT(*) AS c FROM user_jobs WHERE company = ?", (code,)).fetchone()["c"])
            tot_sal = float(row["total_salary_orbs"] or 0.0)
            rank_above = int(conn.execute("SELECT COUNT(*) AS c FROM user_jobs WHERE company = ? AND total_salary_orbs > ?", (code, tot_sal)).fetchone()["c"])
            top_rank = rank_above + 1
            sal_7d = float(conn.execute(
                "SELECT COALESCE(SUM(salary_delta), 0) AS s FROM job_activity_logs WHERE discord_id = ? AND company = ? AND action = 'work' AND created_ts >= ?",
                (uid_s, code, now_t - 7 * 86400),
            ).fetchone()["s"])
            logs = conn.execute(
                "SELECT action, note, created_ts FROM job_activity_logs WHERE discord_id = ? AND company = ? ORDER BY id DESC LIMIT 3",
                (uid_s, code),
            ).fetchall()

    is_prob = str(row["status"] or "probation") == "probation"
    status_txt = "🟡 Đang thử việc" if is_prob else "🟢 Chính thức"
    joined_ts = float(row["joined_ts"] or now_t)
    c_days = int(row["contract_days"] or 10)
    days_elapsed = max(0, int((now_t - joined_ts) // 86400))
    days_left = max(0, c_days - days_elapsed)
    prob_deadline_days = max(0, int(((joined_ts + info["probation_hours"] * 3600) - now_t + 86399) // 86400))
    weekly_out = float(row["weekly_orbs"] or 0.0) if str(row["week_key"] or "") == wk else 0.0
    act_labels = {"join": "Vào làm", "work": "Làm việc", "promote": "Chính thức", "withdraw": "Rút lương", "quit": "Nghỉ việc"}
    log_lines = [f"• `{_fmt_rel_time(r['created_ts'])}` — **{act_labels.get(r['action'], r['action'])}**: {r['note']}" for r in logs]

    if discord is None or not hasattr(getattr(discord, "Embed", None), "add_field"):
        return (
            f"🏛️ Trang Chủ Nhân Viên - {info['name']} ({code})\n"
            f"Trạng thái: {status_txt} | % Lương: {info['salary_pct']}% | Chưa rút: {float(row['unpaid_salary_orbs'] or 0):.2f} Orbs\n"
            f"Sản lượng tuần: {weekly_out:.1f}/{info['min_weekly_orbs']} Orbs | Lệnh: `{info['job_cmd']}`"
        ), True

    emb = discord.Embed(title=f"🏛️ Trang Chủ Nhân Viên - {info['name']}", color=0x0EA5E9 if not is_prob else 0xF59E0B)
    emb.add_field(name="📝 Ghi Chú Giám Đốc", value=f"*{info['director_note']}*", inline=False)
    emb.add_field(name="📌 Trạng Thái", value=status_txt, inline=False)
    emb.add_field(name="📅 Ngày Bắt Đầu", value=_fmt_vn_date_from_ts(joined_ts), inline=False)
    emb.add_field(name="👥 Nhân Viên", value=f"`{staff:,}/{info['max_staff']:,}`", inline=False)
    emb.add_field(name="📈 Tổng Sản Lượng Đóng Góp", value=f"`{float(row['total_orbs'] or 0.0):,.1f}` {ep.ORBS_ICON}", inline=False)
    emb.add_field(name="🏆 Tổng Lương Tích Lũy", value=f"`{tot_sal:,.1f}` {ep.ORBS_ICON} *(Top {top_rank} công ty)*", inline=False)
    emb.add_field(name="💰 Lương Chưa Rút", value=f"`{float(row['unpaid_salary_orbs'] or 0.0):,.1f}` {ep.ORBS_ICON}", inline=False)
    emb.add_field(name="📊 Sản Lượng Tuần Này", value=f"`{weekly_out:,.1f}` / `{info['min_weekly_orbs']:,}` {ep.ORBS_ICON}", inline=False)
    emb.add_field(name="🧾 Lương 7 Ngày Gần Nhất", value=f"`{sal_7d:,.1f}` {ep.ORBS_ICON}", inline=False)
    emb.add_field(name="🏷️ % Lương Hiện Tại", value=f"`{info['salary_pct']}%`", inline=False)
    if is_prob:
        emb.add_field(
            name="⏱️ Thử Việc",
            value=f"Cần đạt **{info['probation_orbs']:,} Orbs** sản lượng trước **{prob_deadline_days} ngày tới** (hiện có: `{float(row['probation_orbs'] or 0.0):,.1f} Orbs`)",
            inline=False,
        )
    emb.add_field(name="📖 Hướng Dẫn", value=f"Dùng `{info['job_cmd']}` (Cooldown {info['work_cd']}) để thực hiện công việc.", inline=False)
    emb.add_field(name="🕒 Lịch Sử Hoạt Động Gần Nhất", value="\n".join(log_lines) if log_lines else "• *(Chưa có hoạt động)*", inline=False)
    emb.set_footer(text=f"Công ty: {code} • Hợp đồng: {c_days} ngày (còn {days_left} ngày)")
    return emb, True


if discord is not None and hasattr(discord, "ui") and hasattr(discord.ui, "View"):
    class EmployeeHomeView(discord.ui.View):
        def __init__(self, author_id: int, author_name: str):
            super().__init__(timeout=300)
            self.author_id = int(author_id)
            self.author_name = author_name

        async def _check_owner(self, interaction) -> bool:
            if interaction.user.id != self.author_id:
                await interaction.response.send_message("⚠️ Bảng nhân viên này không phải của bạn! Gõ `sjobinfo` để mở bảng riêng.", ephemeral=True)
                return False
            return True

        @discord.ui.button(label="Rút Lương", emoji="💵", style=discord.ButtonStyle.success, row=0)
        async def btn_withdraw(self, interaction, _button):
            if not await self._check_owner(interaction):
                return
            _ok, msg = await asyncio.to_thread(withdraw_job_salary, str(self.author_id), self.author_name)
            emb, has_job = await asyncio.to_thread(build_employee_home_embed, str(self.author_id), self.author_name)
            await interaction.response.edit_message(embed=emb if has_job else None, view=self if has_job else None)
            await interaction.followup.send(msg, ephemeral=True)

        @discord.ui.button(label="Nghỉ Việc", emoji="🚪", style=discord.ButtonStyle.danger, row=0)
        async def btn_quit(self, interaction, _button):
            if not await self._check_owner(interaction):
                return
            _ok, msg = await asyncio.to_thread(resign_job, str(self.author_id), self.author_name)
            await interaction.response.edit_message(content=msg, embed=None, view=None)

        @discord.ui.button(label="Tải Lại", emoji="🔄", style=discord.ButtonStyle.primary, row=0)
        async def btn_refresh(self, interaction, _button):
            if not await self._check_owner(interaction):
                return
            emb, has_job = await asyncio.to_thread(build_employee_home_embed, str(self.author_id), self.author_name)
            if has_job:
                await interaction.response.edit_message(embed=emb, view=self)
            else:
                await interaction.response.edit_message(content="💼 Bạn chưa làm việc tại công ty nào. Gõ `sjob` để xin việc!", embed=None, view=None)


async def handle_job_ui_command(message, cmd: str) -> bool:
    author = message.author
    uid = str(author.id)
    uname = getattr(author, "display_name", None) or getattr(author, "name", uid)
    if cmd in ("sjob", "sjoblist", "scongty"):
        if discord is not None and hasattr(discord, "ui"):
            await message.channel.send(embed=build_job_hub_embed(), view=JobHubView(author.id))
        else:
            await message.channel.send(ep.get_job_list_text())
        return True
    if cmd in ("sjobinfo", "strangchu", "snhanvien", "scongtyhome"):
        emb, has_job = await asyncio.to_thread(build_employee_home_embed, uid, uname)
        if not has_job:
            await message.channel.send("💼 Bạn chưa xin việc tại công ty nào. Gõ `sjob` để chọn 1 trong 7 tập đoàn nhé!")
        elif isinstance(emb, str):
            await message.channel.send(emb)
        else:
            view = EmployeeHomeView(author.id, uname) if (discord is not None and hasattr(discord, "ui")) else None
            await message.channel.send(embed=emb, view=view)
        return True
    if cmd in JOB_CMD_TO_CODE:
        _, reply = await asyncio.to_thread(do_company_job, uid, uname, cmd)
        await message.channel.send(reply)
        return True
    if cmd in ("srutluong",):
        _, reply = await asyncio.to_thread(withdraw_job_salary, uid, uname)
        await message.channel.send(reply)
        return True
    if cmd in ("snghiviec", "squitjob"):
        _, reply = await asyncio.to_thread(resign_job, uid, uname)
        await message.channel.send(reply)
        return True
    return False
