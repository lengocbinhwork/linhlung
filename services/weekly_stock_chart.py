"""Sinh biểu đồ PNG biến động giá cổ phiếu theo tuần (7 ngày gần nhất).

Chỉ phụ thuộc shared/ và services.db_core (0 phụ thuộc ngược).
Ưu tiên matplotlib (backend Agg); tự động fallback sang Pillow nếu thiếu matplotlib.
"""
from __future__ import annotations

import io
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from services.db_core import _DB_LOCK, _connect
from shared.logger_setup import get_logger

_log = get_logger("weekly_stock_chart")
_VN_TZ = timezone(timedelta(hours=7))


def fetch_weekly_stock_series(symbol: str, days: int = 7) -> dict[str, Any]:
    """Lấy chuỗi giá lịch sử 7 ngày và thông tin mã cổ phiếu từ SQLite."""
    sym = str(symbol or "").strip().upper()
    cutoff = time.time() - max(1, int(days)) * 86400.0
    name = sym
    cur_price = 0.0
    prev_price = 0.0
    points: list[tuple[float, float]] = []

    try:
        with _DB_LOCK:
            with _connect() as conn:
                m_row = conn.execute(
                    "SELECT symbol, name, price, prev_price FROM stock_market WHERE symbol = ?",
                    (sym,),
                ).fetchone()
                if m_row:
                    sym = str(m_row["symbol"])
                    name = str(m_row["name"] or sym)
                    cur_price = float(m_row["price"] or 0.0)
                    prev_price = float(m_row["prev_price"] or cur_price)
                rows = conn.execute(
                    """
                    SELECT ts, price FROM stock_price_history
                    WHERE symbol = ? AND timeframe = '1d' AND ts >= ?
                    ORDER BY ts ASC
                    """,
                    (sym, cutoff),
                ).fetchall()
                points = [(float(r["ts"]), float(r["price"])) for r in rows]
    except sqlite3.Error as exc:
        _log.debug("[WEEKLY-CHART] Lỗi đọc SQLite cho %s: %s", sym, exc)

    if not points and cur_price > 0:
        now = time.time()
        base = prev_price if prev_price > 0 else cur_price
        points = [(now - 86400.0, base), (now, cur_price)]
    return {
        "symbol": sym,
        "name": name,
        "current_price": cur_price,
        "prev_price": prev_price,
        "points": points,
    }


def _render_with_matplotlib(series: dict[str, Any]) -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    pts = series["points"]
    xs = [datetime.fromtimestamp(ts, tz=_VN_TZ).strftime("%d/%m") for ts, _ in pts]
    ys = [price for _, price in pts]
    up = (ys[-1] >= ys[0]) if len(ys) >= 2 else True
    line_color = "#16a34a" if up else "#dc2626"

    fig, ax = plt.subplots(figsize=(7.2, 3.6), dpi=120)
    fig.patch.set_facecolor("#0f172a")
    ax.set_facecolor("#1e293b")
    ax.plot(range(len(ys)), ys, color=line_color, linewidth=2.2, marker="o", markersize=3.5)
    ax.fill_between(range(len(ys)), ys, min(ys), color=line_color, alpha=0.14)
    ax.set_title(
        f"{series['symbol']} — Biểu đồ tuần ({ys[-1]:,.0f} Ngân phiếu)",
        color="#f8fafc",
        fontsize=11,
        pad=10,
    )
    step = max(1, len(xs) // 6)
    ax.set_xticks(list(range(0, len(xs), step)))
    ax.set_xticklabels([xs[i] for i in range(0, len(xs), step)], color="#cbd5e1", fontsize=8)
    ax.tick_params(axis="y", colors="#cbd5e1", labelsize=8)
    ax.grid(color="#334155", linestyle="--", linewidth=0.6, alpha=0.7)
    for spine in ax.spines.values():
        spine.set_color("#475569")

    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
    plt.close(fig)
    return buf.getvalue()


def _render_with_pillow(series: dict[str, Any]) -> bytes:
    from PIL import Image, ImageDraw

    w, h = 720, 360
    img = Image.new("RGB", (w, h), (15, 23, 42))
    draw = ImageDraw.Draw(img)
    pts = series["points"]
    ys = [p for _, p in pts]
    lo, hi = min(ys), max(ys)
    span = (hi - lo) or 1.0
    pad_l, pad_r, pad_t, pad_b = 50, 30, 48, 40
    up = (ys[-1] >= ys[0]) if len(ys) >= 2 else True
    color = (22, 163, 74) if up else (220, 38, 38)

    coords = []
    n = max(1, len(ys) - 1)
    for idx, val in enumerate(ys):
        x = pad_l + (w - pad_l - pad_r) * (idx / n)
        y = pad_t + (h - pad_t - pad_b) * (1.0 - (val - lo) / span)
        coords.append((x, y))
    if len(coords) >= 2:
        draw.line(coords, fill=color, width=3)
    draw.rectangle([pad_l, pad_t, w - pad_r, h - pad_b], outline=(71, 85, 105), width=1)
    draw.text((pad_l, 16), f"{series['symbol']} - Weekly ({ys[-1]:,.0f} Ngân phiếu)", fill=(248, 250, 252))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def render_weekly_stock_chart_png(symbol: str, days: int = 7) -> bytes:
    """Sinh ảnh PNG biến động giá cổ phiếu 7 ngày gần nhất."""
    series = fetch_weekly_stock_series(symbol, days=days)
    if not series["points"]:
        series["points"] = [(time.time() - 86400.0, 100.0), (time.time(), 100.0)]
    try:
        return _render_with_matplotlib(series)
    except (ImportError, RuntimeError, OSError, ValueError) as exc:
        _log.debug("[WEEKLY-CHART] Fallback sang Pillow cho %s: %s", symbol, exc)
        return _render_with_pillow(series)
