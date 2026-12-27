"""
stock_ui.py — Sàn Giao Dịch Chứng Khoán tương tác (`scp`, `scophieu`) theo đúng UI MingSengBot:
  • Màn hình tổng quan: Tóm tắt thị trường theo giờ (biến động rổ giá, tăng/giảm, mã nóng, cạn thanh khoản)
    + Thuế giao dịch Mua/Bán 10% + Giới hạn sở hữu 5%/người + Select Menu 21 mã cổ phiếu.
  • Màn hình chi tiết mã: Biểu đồ vùng (Area Line Chart) nền tối PNG xuất trực tiếp bằng Pillow,
    hỗ trợ chuyển đổi 4 khung thời gian: Giờ (1h), Ngày (1d), Tháng (1m), Năm (1y).
  • Nút Mua / Bán Cổ Phiếu mở Modal nhập số lượng, trừ/cộng thuế 10% nguyên tử trong SQLite.
"""
from __future__ import annotations
from decimal import Decimal, ROUND_HALF_UP

import asyncio
import datetime as _dt
import io
import os
import random
import time
from typing import Any

try:
    import discord
except ImportError:  # pragma: no cover
    discord = None  # type: ignore[assignment]

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]
    ImageFont = None  # type: ignore[assignment]

import economy.economy_plus as ep
from services.db_core import _DB_LOCK, _connect

# Hằng số tiền tệ dùng Decimal tuyệt đối (không dùng float cho phép tính tiền).
TRADE_TAX_RATE = Decimal("0.10")
MAX_OWN_PCT = Decimal("0.05")
DEFAULT_TOTAL_SHARES = 4000


def _calc_tax(gross: int) -> int:
    """Thuế giao dịch 10% làm tròn ROUND_HALF_UP hoàn toàn bằng Decimal."""
    return int((Decimal(int(gross)) * TRADE_TAX_RATE).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _db_float(value: Decimal) -> float:
    """Ép Decimal -> float CHỈ ở ranh giới cột REAL của SQLite (avg_cost).

    Không dùng cho phép tính tiền; mọi phép tính trung gian phải giữ Decimal.
    """
    return float(value)

# (nhãn nút, số điểm hiển thị, bước thời gian tính bằng giây, biên độ dao động mỗi bước)
TIMEFRAMES: dict[str, tuple[str, int, int, float]] = {
    "1h": ("Giờ", 36, 100, 0.014),       # ~1 giờ (mỗi ~100 giây)
    "1d": ("Ngày", 24, 3600, 0.028),     # 24 giờ (mỗi giờ)
    "1m": ("Tháng", 30, 86400, 0.045),   # 30 ngày (mỗi ngày)
    "1y": ("Năm", 12, 30 * 86400, 0.095),  # 12 tháng (mỗi tháng)
}

# Đúng 21 công ty theo ảnh chụp màn hình MingSengBot (1000040606.jpg & 1000040607.jpg)
STOCK_CATALOG: dict[str, dict[str, Any]] = {
    "VAPH": {
        "emoji": "🏢",
        "name": "Tập Đoàn Đa Ngành Vạn Phát",
        "sector": "Khoáng sản & BĐS",
        "base_price": 14352,
        "total_shares": 4000,
        "bankrupt": False,
        "vol": 1.15,
        "short_desc": "Chuyên thâu tóm các bất động sản và mỏ khoáng sản ảo trong server.",
    },
    "NEXT": {
        "emoji": "🤖",
        "name": "Công Ty Cổ Phần Công Nghệ Tương Lai",
        "sector": "Công nghệ",
        "base_price": 484927,
        "total_shares": 4000,
        "bankrupt": False,
        "vol": 1.25,
        "short_desc": "Phát triển phần mềm, AI và hạ tầng điện toán thế hệ mới.",
    },
    "RICH": {
        "emoji": "🐳",
        "name": "Công Ty TNHH Đầu Tư & Thịnh Vượng",
        "sector": "Tài chính",
        "base_price": 6909,
        "total_shares": 4000,
        "bankrupt": False,
        "vol": 1.1,
        "short_desc": "Quỹ đầu tư mạo hiểm chuyên gom hàng vốn hóa nhỏ.",
    },
    "GEMX": {
        "emoji": "💎",
        "name": "Công Ty Cổ Phần Khai Thác Đá Quý",
        "sector": "Khoáng sản",
        "base_price": 1054263,
        "total_shares": 2000,
        "bankrupt": False,
        "vol": 1.35,
        "short_desc": "Khai thác và chế tác kim cương, đá quý cao cấp.",
    },
    "FISH": {
        "emoji": "🐟",
        "name": "Hợp Tác Xã Đánh Bắt Thủy Hải Sản",
        "sector": "Nông ngư",
        "base_price": 39378,
        "total_shares": 4000,
        "bankrupt": False,
        "vol": 0.95,
        "short_desc": "Cung ứng cá hồi, hải sản tươi sống cho toàn server.",
    },
    "BOBA": {
        "emoji": "🧋",
        "name": "Công Ty Cổ Phần Trà Sữa Thức Đêm",
        "sector": "F&B",
        "base_price": 2663,
        "total_shares": 5000,
        "bankrupt": False,
        "vol": 1.0,
        "short_desc": "Chuỗi trà sữa trân châu phục vụ cú đêm cày game.",
    },
    "NOOD": {
        "emoji": "🍜",
        "name": "Tổng Công Ty Mì Gói Ăn Liền",
        "sector": "Tiêu dùng",
        "base_price": 0,
        "total_shares": 4000,
        "bankrupt": True,
        "vol": 0.0,
        "short_desc": "Đã phá sản và ngừng giao dịch do nợ nần chồng chất.",
    },
    "LUCK": {
        "emoji": "🧿",
        "name": "Công Ty TNHH Hệ Tâm Linh",
        "sector": "Dịch vụ",
        "base_price": 36443,
        "total_shares": 4000,
        "bankrupt": False,
        "vol": 1.4,
        "short_desc": "Cung cấp dịch vụ giải hạn, xin vía và xem phong thủy.",
    },
    "LOTO": {
        "emoji": "🎰",
        "name": "Tập Đoàn Xổ Số & Sòng Bạc Hoàng Gia",
        "sector": "Giải trí",
        "base_price": 800231,
        "total_shares": 2500,
        "bankrupt": False,
        "vol": 1.5,
        "short_desc": "Vận hành sòng bạc, xổ số và giải đấu may rủi lớn nhất.",
    },
    "MEME": {
        "emoji": "🐸",
        "name": "Tập Đoàn Truyền Thông & Meme Toàn Cầu",
        "sector": "Truyền thông",
        "base_price": 0,
        "total_shares": 4000,
        "bankrupt": False,
        "vol": 0.0,
        "short_desc": "Tạm cạn thanh khoản, chờ gọi vốn vòng tiếp theo.",
    },
    "SLEP": {
        "emoji": "💤",
        "name": "Học Viện Ngủ Đông & Nghỉ Dưỡng Trực Tuyến",
        "sector": "Nghỉ dưỡng",
        "base_price": 0,
        "total_shares": 4000,
        "bankrupt": False,
        "vol": 0.0,
        "short_desc": "Tạm cạn thanh khoản, cổ phiếu đang đóng băng.",
    },
    "HOPE": {
        "emoji": "🕊️",
        "name": "Quỹ Tấm Lòng Vàng Server",
        "sector": "Từ thiện",
        "base_price": 0,
        "total_shares": 4000,
        "bankrupt": False,
        "vol": 0.0,
        "short_desc": "Quỹ phi lợi nhuận, hiện chưa mở thanh khoản giao dịch.",
    },
    "SHAR": {
        "emoji": "🚀",
        "name": "Công Ty Cổ Phần Khai Thác Tiểu Hành Tinh",
        "sector": "Vũ trụ",
        "base_price": 256773,
        "total_shares": 3000,
        "bankrupt": False,
        "vol": 1.45,
        "short_desc": "Phóng tàu khai khoáng ngoài không gian, rủi ro và biên độ cao.",
    },
    "SUSI": {
        "emoji": "🍣",
        "name": "Chuỗi Nhà Hàng Sushi & Omakase Server",
        "sector": "F&B",
        "base_price": 51245,
        "total_shares": 4000,
        "bankrupt": False,
        "vol": 1.05,
        "short_desc": "Chuỗi nhà hàng Nhật cao cấp, đối thủ trực tiếp của VAPH.",
    },
    "ORBS": {
        "emoji": "🔮",
        "name": "Tập Đoàn Tín Dụng & Cho Vay Văn ngọc khóa",
        "sector": "Tài chính",
        "base_price": 41034,
        "total_shares": 4000,
        "bankrupt": False,
        "vol": 1.1,
        "short_desc": "Quản lý thanh khoản và tín dụng nội tệ Văn ngọc khóa.",
    },
    "ECOS": {
        "emoji": "🌿",
        "name": "Công Ty Nông Nghiệp & Sinh Thái Xanh",
        "sector": "Nông nghiệp",
        "base_price": 3509,
        "total_shares": 5000,
        "bankrupt": False,
        "vol": 0.85,
        "short_desc": "Canh tác hữu cơ bền vững, biến động giá ổn định.",
    },
    "LOGX": {
        "emoji": "🚚",
        "name": "Tập Đoàn Vận Tải & Lô-gi-stíc Toàn Cầu",
        "sector": "Vận tải",
        "base_price": 97754,
        "total_shares": 4000,
        "bankrupt": False,
        "vol": 0.95,
        "short_desc": "Hệ thống kho bãi và giao vận xuyên server.",
    },
    "MEDX": {
        "emoji": "🏥",
        "name": "Viện Nghiên Cứu Dược Phẩm & Y Tế Cao Cấp",
        "sector": "Y tế",
        "base_price": 20430,
        "total_shares": 4000,
        "bankrupt": False,
        "vol": 1.1,
        "short_desc": "Chế tạo dược phẩm, vắc-xin và thiết bị y tế hiện đại.",
    },
    "TRSH": {
        "emoji": "🗑️",
        "name": "Công Ty TNHH Môi Trường & Tái Chế Nhân Phẩm",
        "sector": "Môi trường",
        "base_price": 42766,
        "total_shares": 4000,
        "bankrupt": False,
        "vol": 1.2,
        "short_desc": "Thu gom và tái chế vật phẩm phế thải trên toàn server.",
    },
    "WOOD": {
        "emoji": "🪵",
        "name": "Công Xưởng Cơ Khí & Công Cụ Lâm Nghiệp",
        "sector": "Công nghiệp",
        "base_price": 12155814,
        "total_shares": 1000,
        "bankrupt": False,
        "vol": 1.35,
        "short_desc": "Luyện thép, rèn rìu chặt cây và cung ứng gỗ quý.",
    },
    "PIXL": {
        "emoji": "👾",
        "name": "Tập Đoàn Công Nghệ & Đồ Họa Pi Xeo",
        "sector": "Công nghệ",
        "base_price": 104177,
        "total_shares": 4000,
        "bankrupt": False,
        "vol": 1.15,
        "short_desc": "Sản xuất game, đồ họa pixel và giải trí số.",
    },
}


# ==============================================================================
# 1. KHỞI TẠO & CẬP NHẬT LỊCH SỬ BIẾN ĐỘNG 4 KHUNG THỜI GIAN (1h/1d/1m/1y)
# ==============================================================================
def _prefetch_history_stats_locked(conn) -> dict[tuple[str, str], tuple[int, float, float | None]]:
    """Đọc một lần thống kê lịch sử cho mọi (symbol, timeframe) bằng tối đa 2 query.

    Giá trị: (count, max_ts, last_price). Tránh N+1 SELECT/DELETE khi render chart.
    """
    stats: dict[tuple[str, str], list[Any]] = {}
    rows = conn.execute(
        """
        SELECT symbol, timeframe, COUNT(*) AS c, MAX(ts) AS max_ts
        FROM stock_price_history
        GROUP BY symbol, timeframe
        """
    ).fetchall()
    for row in rows:
        key = (str(row["symbol"]), str(row["timeframe"]))
        stats[key] = [int(row["c"] or 0), float(row["max_ts"] or 0.0), None]

    last_rows = conn.execute(
        """
        SELECT h.symbol, h.timeframe, h.price
        FROM stock_price_history h
        JOIN (
            SELECT symbol, timeframe, MAX(ts) AS max_ts
            FROM stock_price_history
            GROUP BY symbol, timeframe
        ) m
            ON m.symbol = h.symbol
            AND m.timeframe = h.timeframe
            AND m.max_ts = h.ts
        GROUP BY h.symbol, h.timeframe
        """
    ).fetchall()
    for row in last_rows:
        key = (str(row["symbol"]), str(row["timeframe"]))
        if key in stats:
            stats[key][2] = float(row["price"])
    return {key: (int(value[0]), float(value[1]), value[2]) for key, value in stats.items()}


def _ensure_history_for_symbol_locked(
    conn,
    sym: str,
    current_price: int,
    info: dict[str, Any],
    now_t: float,
    stats: dict[tuple[str, str], tuple[int, float, float | None]] | None = None,
) -> None:
    rng = random.Random(f"msb_hist_{sym}_{int(now_t // 86400)}")
    vol_mult = float(info.get("vol", 1.0))
    bankrupt = bool(info.get("bankrupt")) or current_price <= 0

    for tf, (_, count, step_sec, base_amp) in TIMEFRAMES.items():
        if stats is None:
            cnt_row = conn.execute(
                "SELECT COUNT(*) AS c, MAX(ts) AS max_ts FROM stock_price_history WHERE symbol = ? AND timeframe = ?",
                (sym, tf),
            ).fetchone()
            existing_cnt = int(cnt_row["c"] or 0) if cnt_row else 0
            max_ts = float(cnt_row["max_ts"] or 0.0) if cnt_row else 0.0
            last_p: float | None = None
        else:
            existing_cnt, max_ts, last_p = stats.get((sym, tf), (0, 0.0, None))

        if existing_cnt < 2:
            conn.execute("DELETE FROM stock_price_history WHERE symbol = ? AND timeframe = ?", (sym, tf))
            if bankrupt:
                pts = [(now_t - (count - 1 - i) * step_sec, 0.0) for i in range(count)]
            else:
                # Dựng chuỗi ngược từ giá hiện tại để điểm cuối khớp chính xác giá thực tế
                prices = [float(current_price)]
                amp = base_amp * vol_mult
                for _ in range(count - 1):
                    delta = rng.uniform(-amp, amp)
                    prev_p = max(10.0, prices[-1] / (1.0 + delta))
                    prices.append(prev_p)
                prices.reverse()
                pts = [(now_t - (count - 1 - i) * step_sec, round(prices[i], 2)) for i in range(count)]
            conn.executemany(
                "INSERT INTO stock_price_history (symbol, timeframe, ts, price) VALUES (?, ?, ?, ?)",
                [(sym, tf, ts, p) for ts, p in pts],
            )
            continue

        # Append các điểm mới nếu đã qua bước thời gian tương ứng
        if now_t - max_ts >= step_sec:
            steps = min(count, int((now_t - max_ts) // step_sec))
            if stats is None:
                last_p_row = conn.execute(
                    "SELECT price FROM stock_price_history WHERE symbol = ? AND timeframe = ? ORDER BY ts DESC LIMIT 1",
                    (sym, tf),
                ).fetchone()
                last_p = float(last_p_row["price"]) if last_p_row else float(current_price)
            elif last_p is None:
                last_p = float(current_price)
            amp = base_amp * vol_mult
            new_pts = []
            cur_p = last_p
            for s_idx in range(1, steps + 1):
                ts = max_ts + s_idx * step_sec
                if bankrupt:
                    cur_p = 0.0
                elif s_idx == steps:
                    cur_p = float(current_price)
                else:
                    cur_p = max(10.0, round(cur_p * (1.0 + random.uniform(-amp, amp)), 2))
                new_pts.append((sym, tf, ts, cur_p))
            conn.executemany(
                "INSERT INTO stock_price_history (symbol, timeframe, ts, price) VALUES (?, ?, ?, ?)",
                new_pts,
            )
            # Giữ tối đa `count` điểm gần nhất cho gọn DB
            conn.execute(
                """
                DELETE FROM stock_price_history
                WHERE symbol = ? AND timeframe = ? AND id NOT IN (
                    SELECT id FROM stock_price_history
                    WHERE symbol = ? AND timeframe = ?
                    ORDER BY ts DESC LIMIT ?
                )
                """,
                (sym, tf, sym, tf, count),
            )


def ensure_and_drift_all_stocks_locked(conn) -> dict[str, dict[str, Any]]:
    now_t = time.time()
    rows = conn.execute("SELECT * FROM stock_market").fetchall()
    existing = {str(r["symbol"]): dict(r) for r in rows}
    history_stats = _prefetch_history_stats_locked(conn)

    for sym, info in STOCK_CATALOG.items():
        if sym not in existing:
            conn.execute(
                """
                INSERT INTO stock_market
                    (symbol, name, sector, price, prev_price, updated_ts, total_shares, sold_shares, bankrupt, short_desc, emoji)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sym,
                    info["name"],
                    info["sector"],
                    info["base_price"],
                    info["base_price"],
                    now_t,
                    info["total_shares"],
                    0,
                    1 if info["bankrupt"] else 0,
                    info["short_desc"],
                    info["emoji"],
                ),
            )
            existing[sym] = {
                "symbol": sym,
                "name": info["name"],
                "sector": info["sector"],
                "price": info["base_price"],
                "prev_price": info["base_price"],
                "updated_ts": now_t,
                "total_shares": info["total_shares"],
                "sold_shares": 0,
                "bankrupt": 1 if info["bankrupt"] else 0,
                "short_desc": info["short_desc"],
                "emoji": info["emoji"],
            }
        else:
            row = existing[sym]
            # Đồng bộ metadata mới nếu bảng vừa nâng cấp schema
            if not row.get("short_desc") or not row.get("total_shares"):
                conn.execute(
                    "UPDATE stock_market SET name=?, sector=?, total_shares=?, bankrupt=?, short_desc=?, emoji=? WHERE symbol=?",
                    (
                        info["name"],
                        info["sector"],
                        info["total_shares"],
                        1 if info["bankrupt"] else 0,
                        info["short_desc"],
                        info["emoji"],
                        sym,
                    ),
                )
                row["name"] = info["name"]
                row["sector"] = info["sector"]
                row["total_shares"] = info["total_shares"]
                row["bankrupt"] = 1 if info["bankrupt"] else 0
                row["short_desc"] = info["short_desc"]
                row["emoji"] = info["emoji"]

            if not info["bankrupt"] and int(row["price"]) > 0:
                if now_t - float(row["updated_ts"] or 0.0) >= 600.0:  # drift mỗi 10 phút
                    old_p = int(row["price"])
                    amp = 0.035 * float(info.get("vol", 1.0))
                    new_p = max(50, int(round(old_p * (1.0 + random.uniform(-amp, amp)))))
                    conn.execute(
                        "UPDATE stock_market SET prev_price = ?, price = ?, updated_ts = ? WHERE symbol = ?",
                        (old_p, new_p, now_t, sym),
                    )
                    row["prev_price"] = old_p
                    row["price"] = new_p
                    row["updated_ts"] = now_t

        _ensure_history_for_symbol_locked(
            conn, sym, int(existing[sym]["price"]), info, now_t, stats=history_stats
        )

    return {s: existing[s] for s in STOCK_CATALOG}


def get_stock_history(symbol: str, timeframe: str = "1d") -> tuple[dict[str, Any], list[tuple[float, float]]]:
    sym = symbol.upper()
    tf = timeframe if timeframe in TIMEFRAMES else "1d"
    with _DB_LOCK:
        with _connect() as conn:
            all_st = ensure_and_drift_all_stocks_locked(conn)
            info = all_st[sym]
            rows = conn.execute(
                "SELECT ts, price FROM stock_price_history WHERE symbol = ? AND timeframe = ? ORDER BY ts ASC",
                (sym, tf),
            ).fetchall()
    return info, [(float(r["ts"]), float(r["price"])) for r in rows]


def build_market_recap() -> tuple[str, dict[str, dict[str, Any]]]:
    """Tóm tắt toàn sàn giống khối 'Do AI tóm tắt lúc HH:MM' trên ảnh MingSengBot."""
    with _DB_LOCK:
        with _connect() as conn:
            stocks = ensure_and_drift_all_stocks_locked(conn)
            hist_rows = conn.execute(
                "SELECT symbol, ts, price FROM stock_price_history WHERE timeframe = '1d' ORDER BY ts ASC"
            ).fetchall()

    by_sym: dict[str, list[float]] = {}
    for r in hist_rows:
        by_sym.setdefault(str(r["symbol"]), []).append(float(r["price"]))

    now_str = _dt.datetime.now().strftime("%H:%M")
    rising = 0
    falling = 0
    zero_cnt = 0
    basket_now = 0.0
    basket_12h = 0.0
    basket_prev = 0.0
    best: tuple[float, str, float] | None = None
    worst: tuple[float, str, float] | None = None
    swing: tuple[float, str, float, float] | None = None

    for sym, st in stocks.items():
        p_now = float(st["price"])
        if p_now <= 0 or st.get("bankrupt"):
            zero_cnt += 1
            continue
        series = by_sym.get(sym, [p_now])
        p_prev = series[-2] if len(series) >= 2 else p_now
        p_12h = series[max(0, len(series) - 12)]
        basket_now += p_now
        basket_prev += p_prev
        basket_12h += p_12h

        diff = p_now - p_prev
        pct = (diff / p_prev * 100.0) if p_prev > 0 else 0.0
        if diff >= 0:
            rising += 1
        else:
            falling += 1
        if best is None or pct > best[0]:
            best = (pct, sym, diff)
        if worst is None or pct < worst[0]:
            worst = (pct, sym, diff)
        hi, lo = max(series), min(series)
        sw_pct = ((hi - lo) / hi * 100.0) if hi > 0 else 0.0
        if swing is None or sw_pct > swing[0]:
            swing = (sw_pct, sym, hi, lo)

    d12 = basket_now - basket_12h
    p12 = (d12 / basket_12h * 100.0) if basket_12h > 0 else 0.0
    d1 = basket_now - basket_prev
    p1 = (d1 / basket_prev * 100.0) if basket_prev > 0 else 0.0
    mood = "phục hồi nhẹ" if d1 >= 0 else "điều chỉnh nhẹ"

    parts = [
        f"Trải qua 12 giờ giao dịch (tổng rổ giá **{d12:+,.0f} Ngân phiếu / {p12:+.2f}%**), "
        f"thị trường lúc **{now_str}** ghi nhận nhịp {mood} so với phiên trước (**{d1:+,.0f} Ngân phiếu / {p1:+.2f}%**), "
        f"với **{rising} mã tăng** và **{falling} mã giảm**."
    ]
    if swing:
        parts.append(f" Tâm điểm chú ý thuộc về **`{swing[1]}`** (biên độ đỉnh `{swing[2]:,.0f}` / đáy `{swing[3]:,.0f}`).")
    if best and worst:
        parts.append(
            f" Tăng mạnh nhất: **`{best[1]}`** ({best[2]:+,.0f}, {best[0]:+.2f}%). "
            f"Giảm sâu nhất: **`{worst[1]}`** ({worst[2]:+,.0f}, {worst[0]:+.2f}%)."
        )
    parts.append(f" Toàn sàn hiện có **{zero_cnt}/{len(stocks)} mã** cạn thanh khoản/ngừng giao dịch.")
    return f"🥳 **Tóm tắt thị trường lúc {now_str}:**\n> " + "".join(parts), stocks


# ==============================================================================
from economy.stock_chart_service import (  # noqa: E402,F401
    _format_tick,
    _load_font,
    render_stock_chart_png,
)

# ==============================================================================
# 3. GIAO DỊCH MUA / BÁN CÓ THUẾ 10% & GIỚI HẠN SỞ HỮU 5%
# ==============================================================================
def get_user_holding(uid: str, sym: str) -> int:
    with _DB_LOCK:
        with _connect() as conn:
            row = conn.execute(
                "SELECT qty FROM stock_holdings WHERE discord_id = ? AND symbol = ?",
                (str(uid), sym.upper()),
            ).fetchone()
            return int(row["qty"]) if row else 0


def buy_stock_v2(discord_id: str, display_name: str, symbol_raw: str, qty: int) -> tuple[bool, str]:
    sym = (symbol_raw or "").strip().upper()
    n = int(qty)
    if sym not in STOCK_CATALOG or n <= 0:
        return False, "⚠️ Mã cổ phiếu hoặc số lượng không hợp lệ."
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            ep._ensure_wallet_locked(conn, uid, display_name)
            stocks = ensure_and_drift_all_stocks_locked(conn)
            st = stocks[sym]
            if st.get("bankrupt") or int(st["price"]) <= 0:
                return False, f"🚨 Mã **`{sym}`** hiện đã phá sản hoặc cạn thanh khoản, không thể mua!"

            total_shares = int(st.get("total_shares") or DEFAULT_TOTAL_SHARES)
            sold_shares = int(st.get("sold_shares") or 0)
            max_own = max(1, int(Decimal(total_shares) * MAX_OWN_PCT))

            hrow = conn.execute(
                "SELECT qty, avg_cost FROM stock_holdings WHERE discord_id = ? AND symbol = ?",
                (uid, sym),
            ).fetchone()
            old_q = int(hrow["qty"]) if hrow else 0
            old_avg = Decimal(str(hrow["avg_cost"])) if hrow else Decimal("0")

            if old_q + n > max_own:
                return False, f"⚠️ Giới hạn sở hữu `{sym}` tối đa **{max_own:,} cp** (5% tổng lưu hành). Bạn đang giữ **{old_q:,} cp**."
            if sold_shares + n > total_shares:
                rem = max(0, total_shares - sold_shares)
                return False, f"⚠️ Sàn chỉ còn **{rem:,} cp** `{sym}` lưu hành để bán."

            price = int(st["price"])
            gross = price * n
            tax = _calc_tax(gross)
            total_cost = gross + tax

            cur = conn.execute(
                "UPDATE economy_wallets SET balance = balance - ?, updated_at = ? WHERE discord_id = ? AND balance >= ?",
                (total_cost, ep._now_iso(), uid, total_cost),
            )
            if cur.rowcount != 1:
                w = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
                have = int(w["balance"]) if w else 0
                return False, f"⚠️ Cần **{total_cost:,} {ep.COIN_ICON} Ngân phiếu** (gồm thuế 10% = {tax:,}) để mua {n:,} `{sym}` (hiện có {have:,})."

            new_q = old_q + n
            new_avg_dec = ((Decimal(old_q) * old_avg) + Decimal(gross)) / Decimal(new_q)
            new_avg = _db_float(new_avg_dec.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
            conn.execute(
                "INSERT INTO stock_holdings (discord_id, symbol, qty, avg_cost) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(discord_id, symbol) DO UPDATE SET qty = excluded.qty, avg_cost = excluded.avg_cost",
                (uid, sym, new_q, new_avg),
            )
            conn.execute("UPDATE stock_market SET sold_shares = sold_shares + ? WHERE symbol = ?", (n, sym))
            bal_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_bal = int(bal_row["balance"]) if bal_row else 0
            ep._record_tx_locked(conn, uid, "stock_buy", -total_cost, new_bal, f"Mua {n} {sym} @ {price} (+thuế 10%)")

    return True, (
        f"📈 Đã mua **{n:,} `{sym}`** giá **{price:,} {ep.COIN_ICON}/cp**\n"
        f"• Giá trị: `{gross:,}` • Thuế 10%: `{tax:,}` • Tổng trừ: **-{total_cost:,} Ngân phiếu**\n"
        f"• Số dư ví: **{new_bal:,} Ngân phiếu** • Đang giữ: **{new_q:,}/{max_own:,} cp**"
    )


def sell_stock_v2(discord_id: str, display_name: str, symbol_raw: str, qty: int) -> tuple[bool, str]:
    sym = (symbol_raw or "").strip().upper()
    n = int(qty)
    if sym not in STOCK_CATALOG or n <= 0:
        return False, "⚠️ Mã cổ phiếu hoặc số lượng không hợp lệ."
    uid = str(discord_id)
    with _DB_LOCK:
        with _connect() as conn:
            ep._ensure_wallet_locked(conn, uid, display_name)
            stocks = ensure_and_drift_all_stocks_locked(conn)
            st = stocks[sym]
            price = int(st["price"])
            if st.get("bankrupt") or price <= 0:
                return False, f"🚨 Mã **`{sym}`** đã ngừng giao dịch hoặc giá bằng 0, không thể bán!"

            hrow = conn.execute(
                "SELECT qty, avg_cost FROM stock_holdings WHERE discord_id = ? AND symbol = ?",
                (uid, sym),
            ).fetchone()
            have_q = int(hrow["qty"]) if hrow else 0
            if have_q < n:
                return False, f"⚠️ Bạn chỉ đang giữ **{have_q:,} `{sym}`**, không đủ bán **{n:,}**."

            avg_cost_dec = Decimal(str(hrow["avg_cost"]))
            gross = price * n
            tax = _calc_tax(gross)
            net = gross - tax
            pnl = int((Decimal(net) - (avg_cost_dec * Decimal(n))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

            new_q = have_q - n
            if new_q == 0:
                conn.execute("DELETE FROM stock_holdings WHERE discord_id = ? AND symbol = ?", (uid, sym))
            else:
                conn.execute("UPDATE stock_holdings SET qty = ? WHERE discord_id = ? AND symbol = ?", (new_q, uid, sym))
            conn.execute(
                "UPDATE stock_market SET sold_shares = MAX(0, sold_shares - ?) WHERE symbol = ?",
                (n, sym),
            )
            conn.execute(
                "UPDATE economy_wallets SET balance = balance + ?, updated_at = ? WHERE discord_id = ?",
                (net, ep._now_iso(), uid),
            )
            bal_row = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = ?", (uid,)).fetchone()
            new_bal = int(bal_row["balance"]) if bal_row else net
            ep._record_tx_locked(conn, uid, "stock_sell", net, new_bal, f"Bán {n} {sym} @ {price} (-thuế 10%, pnl {pnl:+,})")

    return True, (
        f"📉 Đã bán **{n:,} `{sym}`** giá **{price:,} {ep.COIN_ICON}/cp**\n"
        f"• Giá trị: `{gross:,}` • Thuế 10%: `-{tax:,}` • Thực nhận: **+{net:,} Ngân phiếu** (Lãi/lỗ: **{pnl:+,}**)\n"
        f"• Số dư ví: **{new_bal:,} Ngân phiếu**"
    )


# ==============================================================================
# 4. DISCORD EMBEDS & INTERACTIVE VIEWS (`scp`)
# ==============================================================================
def build_stock_hub_embed():
    recap, stocks = build_market_recap()
    desc = (
        f"{recap}\n\n"
        "Chào mừng đến với Phố Wall của Server! Hãy chọn một công ty bên dưới để xem biểu đồ "
        "(theo **Giờ / Ngày / Tháng / Năm**), tình hình giao dịch và đầu tư.\n\n"
        "**Lưu ý:**\n"
        f"• Thuế giao dịch (Mua/Bán): `{int(TRADE_TAX_RATE * 100)}%`\n"
        f"• Giới hạn sở hữu: `{int(MAX_OWN_PCT * 100)}%` tổng lưu hành/người."
    )
    emb = discord.Embed(
        title="📈 SÀN GIAO DỊCH CHỨNG KHOÁN LINH LUNG 📈",
        description=desc,
        color=0x22C55E,
    )
    return emb, stocks


def build_stock_detail_embed(uid: str, sym: str, timeframe: str = "1d"):
    tf = timeframe if timeframe in TIMEFRAMES else "1d"
    info, points = get_stock_history(sym, tf)
    owned = get_user_holding(uid, sym)
    total_shares = int(info.get("total_shares") or DEFAULT_TOTAL_SHARES)
    sold_shares = int(info.get("sold_shares") or 0)
    max_own = max(1, int(Decimal(total_shares) * MAX_OWN_PCT))
    own_pct = (owned / total_shares * 100.0) if total_shares > 0 else 0.0
    p_now = int(info["price"])
    p_first = points[0][1] if points else p_now
    is_up = p_now >= p_first
    color = 0x22C55E if is_up else 0xEF4444
    if info.get("bankrupt"):
        color = 0x64748B

    emb = discord.Embed(
        title=f"{info.get('emoji', '📈')} {info['name']} ({sym})",
        description=f"*{info.get('short_desc', '')}*",
        color=color,
    )
    emb.add_field(name="💵 Giá Hiện Tại", value=f"`{p_now:,}` {ep.COIN_ICON}", inline=True)
    emb.add_field(name="📊 Đã Bán / Lưu Hành", value=f"`{sold_shares:,} / {total_shares:,}`", inline=True)
    emb.add_field(name="👤 Cổ Phần Của Bạn", value=f"`{owned:,}` (`{own_pct:.2f}%`)", inline=True)
    filename = f"chart_{sym}_{tf}.png"
    emb.set_image(url=f"attachment://{filename}")
    emb.set_footer(text=f"Giới hạn sở hữu: {max_own:,} cổ phiếu • Khung: {TIMEFRAMES[tf][0]}")
    return emb, filename, info, owned


def _make_select_options(stocks: dict[str, dict[str, Any]], current_sym: str | None = None):
    opts = []
    for sym, st in stocks.items():
        if st.get("bankrupt"):
            desc = "🚨 ĐÃ PHÁ SẢN (NGỪNG GIAO DỊCH)"
        else:
            desc = f"Giá: {int(st['price']):,} Ngân phiếu"
        opts.append(
            discord.SelectOption(
                label=f"{sym} - {st['name']}"[:100],
                value=sym,
                description=desc[:100],
                emoji=st.get("emoji", "📈"),
                default=(sym == current_sym),
            )
        )
    return opts[:25]


StockHubView = None
StockDetailView = None


async def _show_detail_message(interaction, owner_id: str, sym: str, timeframe: str) -> None:
    await interaction.response.defer()
    emb, filename, info, owned = await asyncio.to_thread(build_stock_detail_embed, owner_id, sym, timeframe)
    png_bytes = await asyncio.to_thread(render_stock_chart_png, sym, timeframe)
    _, stocks = await asyncio.to_thread(build_market_recap)
    file = discord.File(io.BytesIO(png_bytes), filename=filename)
    view = StockDetailView(owner_id, stocks, sym, timeframe, info, owned)  # type: ignore[misc]
    await interaction.edit_original_response(embed=emb, attachments=[file], view=view)


async def send_stock_hub(channel, uid: str) -> None:
    if discord is None or not (hasattr(discord, "ui") and hasattr(discord.ui, "View") and hasattr(discord.ui, "Modal")):
        recap, _ = await asyncio.to_thread(build_market_recap)
        await channel.send(recap)
        return
    emb, stocks = await asyncio.to_thread(build_stock_hub_embed)
    await channel.send(embed=emb, view=StockHubView(uid, stocks))  # type: ignore[misc]


if discord is not None:
    import sys as _sys
    from economy.stock_views import build_stock_view_classes as _build_stock_views
    globals().update(_build_stock_views(_sys.modules[__name__]))
