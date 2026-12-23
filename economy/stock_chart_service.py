"""Dịch vụ vẽ biểu đồ PNG cổ phiếu tách từ economy/stock_ui.py."""
from __future__ import annotations
import datetime as _dt

import io
import os
import math
import time
from typing import Any

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover
    Image = ImageDraw = ImageFont = None  # type: ignore[assignment]


# 2. VẼ BIỂU ĐỒ NỀN TỐI PNG (PILLOW) THEO 4 KHUNG THỜI GIAN
# ==============================================================================
def _load_font(size: int, bold: bool = False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


_VN_TZ = _dt.timezone(_dt.timedelta(hours=7))


def _format_tick(ts: float, tf: str) -> str:
    dt = _dt.datetime.fromtimestamp(ts, tz=_VN_TZ)
    if tf == "1h":
        return dt.strftime("%H:%M")
    if tf == "1d":
        return dt.strftime("%H:00")
    if tf == "1m":
        return dt.strftime("%d/%m")
    return dt.strftime("%m/%y")


def render_stock_chart_png(symbol: str, timeframe: str = "1d") -> bytes:
    if Image is None:
        raise RuntimeError("Pillow is required to render stock charts")

    sym = symbol.upper()
    from economy.stock_ui import TIMEFRAMES, get_stock_history
    tf = timeframe if timeframe in TIMEFRAMES else "1d"
    tf_label = TIMEFRAMES[tf][0]
    info, points = get_stock_history(sym, tf)
    if not points:
        points = [(time.time(), float(info["price"]))]

    W, H = 960, 440
    img = Image.new("RGBA", (W, H), (20, 22, 26, 255))
    draw = ImageDraw.Draw(img, "RGBA")

    f_title = _load_font(22, bold=True)
    f_price = _load_font(20, bold=True)
    f_badge = _load_font(15, bold=True)
    f_axis = _load_font(13, bold=False)

    prices = [p for _, p in points]
    tss = [t for t, _ in points]
    p_first = prices[0]
    p_last = prices[-1]
    pct = ((p_last - p_first) / p_first * 100.0) if p_first > 0 else 0.0
    is_up = pct >= 0
    line_rgb = (34, 197, 94) if is_up else (239, 68, 68)
    fill_rgba = (34, 197, 94, 48) if is_up else (239, 68, 68, 48)

    # Khung biểu đồ bên trong
    left, top, right, bottom = 118, 108, 926, 388
    cw, ch = right - left, bottom - top

    # Tiêu đề & giá
    name_txt = f"Mã: {sym} - {info['name']}"
    draw.text((28, 24), name_txt[:54], fill=(241, 245, 249, 255), font=f_title)
    if info.get("bankrupt"):
        price_txt = "0 Xu (ĐÃ PHÁ SẢN - NGỪNG GIAO DỊCH)"
        line_rgb = (148, 163, 184)
        fill_rgba = (148, 163, 184, 30)
    else:
        price_txt = f"{p_last:,.0f} Xu ({pct:+.2f}%)"
    draw.text((28, 58), price_txt, fill=line_rgb + (255,), font=f_price)

    # Nhãn khung thời gian góc phải
    badge_txt = f"Khung: {tf_label}"
    bx0, by0, bx1, by1 = W - 172, 28, W - 28, 62
    draw.rounded_rectangle([bx0, by0, bx1, by1], radius=8, fill=(38, 43, 54, 255), outline=(71, 85, 105, 255))
    draw.text((bx0 + 16, by0 + 8), badge_txt, fill=(226, 232, 240, 255), font=f_badge)

    p_min, p_max = min(prices), max(prices)
    if p_max == p_min:
        pad = max(10.0, p_max * 0.05) if p_max > 0 else 10.0
        p_min = max(0.0, p_min - pad)
        p_max = p_max + pad
    else:
        pad = (p_max - p_min) * 0.12
        p_min = max(0.0, p_min - pad)
        p_max = p_max + pad

    # Lưới ngang + nhãn trục Y
    for i in range(5):
        frac = i / 4.0
        y = top + frac * ch
        val = p_max - frac * (p_max - p_min)
        draw.line([(left, y), (right, y)], fill=(46, 52, 64, 255), width=1)
        lbl = f"{val:,.0f}"
        draw.text((16, y - 8), lbl, fill=(148, 163, 184, 255), font=f_axis)

    # Tọa độ các điểm
    n = len(points)
    coords: list[tuple[float, float]] = []
    for idx, p in enumerate(prices):
        x = left + (idx / max(1, n - 1)) * cw
        y = bottom - ((p - p_min) / max(1e-6, p_max - p_min)) * ch
        coords.append((x, y))

    if len(coords) >= 2:
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        poly = [(coords[0][0], bottom)] + coords + [(coords[-1][0], bottom)]
        odraw.polygon(poly, fill=line_rgb + (52,))
        img = Image.alpha_composite(img, overlay)
        draw = ImageDraw.Draw(img, "RGBA")
        draw.line(coords, fill=line_rgb + (255,), width=3, joint="curve")

    # Chấm tròn ở điểm cuối
    ex, ey = coords[-1]
    draw.ellipse([ex - 7, ey - 7, ex + 7, ey + 7], fill=line_rgb + (90,))
    draw.ellipse([ex - 4, ey - 4, ex + 4, ey + 4], fill=line_rgb + (255,))

    # Nhãn trục X (5-6 mốc trải đều)
    tick_count = min(6, n)
    seen_idx = set()
    for t_i in range(tick_count):
        idx = int(round(t_i * (n - 1) / max(1, tick_count - 1)))
        if idx in seen_idx:
            continue
        seen_idx.add(idx)
        x = coords[idx][0]
        lbl = _format_tick(tss[idx], tf)
        draw.text((max(left, min(right - 44, x - 20)), bottom + 12), lbl, fill=(148, 163, 184, 255), font=f_axis)

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()

