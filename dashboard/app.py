"""Web Dashboard nội bộ nhẹ cho Linh Lung Bot (stdlib http.server, không cần cài thêm thư viện).

Endpoints:
  GET /                  Giao diện HTML xem kinh tế, cổ phiếu, backup, sức khỏe & tìm kiếm FTS5
  GET /health            JSON trạng thái healthcheck (DB, schema, pool, RAM, backup)
  GET /api/overview      JSON tổng quan kinh tế & thị trường chứng khoán
  GET /api/search?q=...  JSON tìm kiếm tiếng Việt qua SQLite FTS5
  GET /chart/<SYM>.png   Biểu đồ PNG biến động giá cổ phiếu 7 ngày

Chạy: python3 -m dashboard.app --host 127.0.0.1 --port 8080
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from services.db_core import _DB_LOCK, _connect
from services.fts_search import fts_index_stats, search_fts
from services.health_monitor import DEFAULT_BACKUP_DIR, collect_health_status
from services.weekly_stock_chart import render_weekly_stock_chart_png


def build_overview_data(backup_dir: str | None = None) -> dict[str, Any]:
    """Đọc số liệu tổng quan kinh tế, cổ phiếu, FTS5 và bản sao lưu từ SQLite."""
    bdir = DEFAULT_BACKUP_DIR if backup_dir is None else backup_dir
    wallet_count = 0
    total_xu = 0
    total_kct = 0
    stocks: list[dict[str, Any]] = []
    try:
        with _DB_LOCK:
            with _connect() as conn:
                w_row = conn.execute(
                    "SELECT COUNT(*) AS cnt, COALESCE(SUM(balance), 0) AS sx, COALESCE(SUM(kct), 0) AS sk FROM economy_wallets"
                ).fetchone()
                if w_row:
                    wallet_count = int(w_row["cnt"])
                    total_xu = int(w_row["sx"])
                    total_kct = int(w_row["sk"])
                s_rows = conn.execute(
                    "SELECT symbol, name, sector, price, prev_price FROM stock_market ORDER BY symbol ASC"
                ).fetchall()
                for r in s_rows:
                    p = float(r["price"] or 0.0)
                    prev = float(r["prev_price"] or p)
                    chg = ((p - prev) / prev * 100.0) if prev > 0 else 0.0
                    stocks.append({
                        "symbol": str(r["symbol"]),
                        "name": str(r["name"]),
                        "sector": str(r["sector"]),
                        "price": p,
                        "change_pct": round(chg, 2),
                    })
    except sqlite3.Error:
        pass

    backups: list[str] = []
    if os.path.isdir(bdir):
        backups = sorted(
            (f for f in os.listdir(bdir) if f.endswith((".db", ".tar.gz"))),
            reverse=True,
        )[:10]

    return {
        "health": collect_health_status(backup_dir=bdir),
        "economy": {
            "wallets": wallet_count,
            "total_xu": total_xu,
            "total_kct": total_kct,
        },
        "stocks": stocks,
        "fts": fts_index_stats(),
        "backups": backups,
    }


def render_dashboard_html(data: dict[str, Any], search_q: str = "", search_hits: list[dict[str, Any]] | None = None) -> str:
    """Sinh HTML responsive nhẹ cho trang chủ Dashboard nội bộ."""
    health = data["health"]
    eco = data["economy"]
    fts = data["fts"]
    stocks = data["stocks"]
    backups = data["backups"]
    hits = search_hits or []

    stock_rows = "".join(
        f"<tr><td><strong>{html.escape(s['symbol'])}</strong></td>"
        f"<td>{html.escape(s['name'])}</td>"
        f"<td>{s['price']:,.0f} Xu</td>"
        f"<td style='color:{'#16a34a' if s['change_pct'] >= 0 else '#dc2626'}'>{s['change_pct']:+.2f}%</td>"
        f"<td><a href='/chart/{html.escape(s['symbol'])}.png' target='_blank'>PNG tuần</a></td></tr>"
        for s in stocks
    ) or "<tr><td colspan='5'>Chưa có dữ liệu cổ phiếu.</td></tr>"

    backup_items = "".join(f"<li><code>{html.escape(b)}</code></li>" for b in backups) or "<li>Chưa có bản sao lưu.</li>"
    hit_items = "".join(
        f"<li><strong>[{html.escape(h['source_type'])}] {html.escape(h['title'])}</strong>: {html.escape(h['content'][:160])}</li>"
        for h in hits
    )
    search_block = f"<ul>{hit_items}</ul>" if hits else ("<p>Không tìm thấy kết quả.</p>" if search_q else "")

    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Linh Lung Bot — Dashboard Nội Bộ</title>
<style>
  body{{font-family:system-ui,-apple-system,sans-serif;background:#0f172a;color:#e2e8f0;margin:0;padding:18px;line-height:1.5}}
  .wrap{{max-width:980px;margin:0 auto}}
  h1{{margin:0 0 6px;font-size:1.45rem;color:#f8fafc}}
  h2{{margin:20px 0 8px;font-size:1.05rem;color:#7dd3fc;border-bottom:1px solid #334155;padding-bottom:4px}}
  .cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin:14px 0}}
  .card{{background:#1e293b;border:1px solid #334155;border-radius:8px;padding:12px}}
  .card .v{{font-size:1.25rem;font-weight:700;color:#4ade80}}
  .card .k{{font-size:0.78rem;color:#94a3b8}}
  table{{width:100%;border-collapse:collapse;background:#1e293b;border-radius:8px;overflow:hidden;font-size:0.88rem}}
  th,td{{padding:8px 10px;border-bottom:1px solid #334155;text-align:left}}
  th{{background:#0f172a;color:#cbd5e1}}
  a{{color:#38bdf8;text-decoration:none}}
  input{{padding:8px 10px;border-radius:6px;border:1px solid #475569;background:#1e293b;color:#f8fafc;width:260px}}
  button{{padding:8px 14px;border-radius:6px;border:0;background:#0284c7;color:#fff;cursor:pointer;font-weight:600}}
  code{{background:#1e293b;padding:2px 5px;border-radius:4px;font-size:0.82rem}}
</style>
</head>
<body>
<div class="wrap">
  <h1>Linh Lung Bot — Dashboard Nội Bộ</h1>
  <div class="cards">
    <div class="card"><div class="v">{'OK' if health['healthy'] else 'CẢNH BÁO'}</div><div class="k">Schema v{health['schema_version']} · {health['rss_mb']} MB RAM</div></div>
    <div class="card"><div class="v">{eco['wallets']}</div><div class="k">Ví thành viên</div></div>
    <div class="card"><div class="v">{eco['total_xu']:,}</div><div class="k">Tổng Xu lưu hành</div></div>
    <div class="card"><div class="v">{eco['total_kct']:,}</div><div class="k">Tổng KCT lưu hành</div></div>
    <div class="card"><div class="v">{fts['total']}</div><div class="k">Chỉ mục FTS5</div></div>
  </div>

  <h2>Tra cứu kiến thức FTS5 (tiếng Việt có/không dấu)</h2>
  <form method="get" action="/">
    <input name="q" value="{html.escape(search_q)}" placeholder="Ví dụ: dong thien thua anh">
    <button type="submit">Tìm</button>
  </form>
  {search_block}

  <h2>Thị trường cổ phiếu &amp; biểu đồ tuần PNG</h2>
  <table>
    <thead><tr><th>Mã</th><th>Tên</th><th>Giá</th><th>Biến động</th><th>Biểu đồ</th></tr></thead>
    <tbody>{stock_rows}</tbody>
  </table>

  <h2>Bản sao lưu gần nhất</h2>
  <ul>{backup_items}</ul>
</div>
</body>
</html>"""


class DashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:  # pragma: no cover
        return

    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/health":
            st = collect_health_status()
            self._send_json(200 if st["healthy"] else 503, st)
            return
        if path == "/api/overview":
            self._send_json(200, build_overview_data())
            return
        if path == "/api/search":
            q = (qs.get("q") or [""])[0]
            self._send_json(200, {"query": q, "results": search_fts(q, limit=10)})
            return
        m_chart = re.fullmatch(r"/chart/([A-Za-z0-9_-]{1,16})\.png", path)
        if m_chart:
            png = render_weekly_stock_chart_png(m_chart.group(1), days=7)
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(png)))
            self.end_headers()
            self.wfile.write(png)
            return

        if path == "/":
            q = (qs.get("q") or [""])[0].strip()
            hits = search_fts(q, limit=10) if q else []
            raw = render_dashboard_html(build_overview_data(), search_q=q, search_hits=hits).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        self._send_json(404, {"error": "Not found"})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chạy Web Dashboard nội bộ cho Linh Lung Bot")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args(argv)
    server = ThreadingHTTPServer((args.host, args.port), DashboardHandler)
    print(f"[DASHBOARD] Listening on http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
