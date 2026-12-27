"""Web Dashboard nội bộ nhẹ cho Linh Lung Bot (stdlib http.server, không cần cài thêm thư viện).

Endpoints:
  GET /                  Giao diện HTML xem kinh tế, cổ phiếu, backup, sức khỏe & tìm kiếm FTS5
  GET /health            JSON trạng thái healthcheck (DB, schema, pool, RAM, backup)
  GET /api/overview      JSON tổng quan kinh tế & thị trường chứng khoán
  GET /api/search?q=...  JSON tìm kiếm tiếng Việt qua SQLite FTS5
  GET /chart/<SYM>.png   Biểu đồ PNG biến động giá cổ phiếu 7 ngày

  GET  /api/admin/stickers?state=pending|approved  Liệt kê sticker chờ duyệt/đã duyệt
  POST /api/admin/shop                 Sửa vật phẩm trong data/shop_items.json
  POST /api/admin/stickers/approve     Duyệt sticker vào data/emotion_media.json
  POST /api/admin/restore              Phục hồi snapshot SQLite từ thư mục backups/

Mọi endpoint /api/admin/* yêu cầu header ``X-Admin-Token`` (hoặc
``Authorization: Bearer ...``) khớp biến môi trường ``DASHBOARD_ADMIN_TOKEN``.
Nếu biến này trống, toàn bộ API ghi bị tắt (403).

Chạy: python3 -m dashboard.app --host 127.0.0.1 --port 8080
Chỉ bind loopback (127.0.0.1/::1/localhost) trừ khi đặt DASHBOARD_ALLOW_ANY_BIND=1
(dùng cho container có port mapping 127.0.0.1:8080:8080).
"""
from __future__ import annotations

import argparse
import hmac
import html
import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from shared import bot_lock
from shared.config import CUSTOM_MEDIA_DIR, DB_PATH, EMOTION_MEDIA_FILE, SHOP_ITEMS_FILE
from shared.logger_setup import get_logger
from services.db_core import _DB_LOCK, _connect, close_thread_connections, log_admin_audit
from services.fts_search import fts_index_stats, search_fts
from services.health_monitor import DEFAULT_BACKUP_DIR, collect_health_status
from services.weekly_stock_chart import render_weekly_stock_chart_png

_log = get_logger("dashboard")


ADMIN_TOKEN_ENV = "DASHBOARD_ADMIN_TOKEN"
ALLOW_ANY_BIND_ENV = "DASHBOARD_ALLOW_ANY_BIND"
MAX_ADMIN_BODY_BYTES = 64 * 1024
MAX_TOKEN_FAILS_ENV = "DASHBOARD_ADMIN_MAX_FAILS"
TOKEN_LOCKOUT_ENV = "DASHBOARD_ADMIN_LOCKOUT_SEC"
DEFAULT_MAX_TOKEN_FAILS = 5
DEFAULT_TOKEN_LOCKOUT_SEC = 60.0
STICKER_EXTS = (".png", ".gif", ".webp", ".apng", ".jpg", ".jpeg")
_SHOP_PRICE_FIELDS = {"sell_price", "buy_price", "price", "stock"}
_SHOP_TEXT_LIMITS = {"name": 80, "emoji": 16, "rarity": 32, "description": 200}
_ADMIN_WRITE_ACTIONS = {
    "/api/admin/shop": "dashboard_shop_update",
    "/api/admin/stickers/approve": "dashboard_sticker_approve",
    "/api/admin/restore": "dashboard_restore",
}


class RestoreBlocked(RuntimeError):
    """Từ chối phục hồi DB nóng vì bot vẫn đang chạy (HTTP 409)."""


# ---------------------------------------------------------------- rate limit token
_token_failures: dict[str, list[float]] = {}
_token_failures_lock = threading.Lock()


def _env_float(name: str, default: float) -> float:
    try:
        val = float((os.environ.get(name) or "").strip())
    except ValueError:
        return default
    return val if val > 0 else default


def _admin_max_fails() -> int:
    return int(_env_float(MAX_TOKEN_FAILS_ENV, DEFAULT_MAX_TOKEN_FAILS))


def _admin_lockout_sec() -> float:
    return _env_float(TOKEN_LOCKOUT_ENV, DEFAULT_TOKEN_LOCKOUT_SEC)


def _recent_failures(ip: str, now: float | None = None) -> list[float]:
    """Số lần nhập sai token còn trong cửa sổ khóa (đã tự dọn mốc quá hạn)."""
    stamp = time.monotonic() if now is None else now
    cutoff = stamp - _admin_lockout_sec()
    with _token_failures_lock:
        kept = [t for t in _token_failures.get(ip, []) if t >= cutoff]
        if kept:
            _token_failures[ip] = kept
        else:
            _token_failures.pop(ip, None)
        return kept


def _register_token_failure(ip: str) -> int:
    stamp = time.monotonic()
    with _token_failures_lock:
        cutoff = stamp - _admin_lockout_sec()
        kept = [t for t in _token_failures.get(ip, []) if t >= cutoff]
        kept.append(stamp)
        _token_failures[ip] = kept
    return len(kept)


def _rate_limit_hit(ip: str) -> bool:
    return len(_recent_failures(ip)) >= _admin_max_fails()


def _reset_token_failures(ip: str) -> None:
    with _token_failures_lock:
        _token_failures.pop(ip, None)


def _reset_rate_limits() -> None:
    """Xóa toàn bộ bộ đếm (dùng cho test / khi đổi cấu hình)."""
    with _token_failures_lock:
        _token_failures.clear()


def _new_request_id() -> str:
    return secrets.token_hex(6)


def _admin_token() -> str:
    return (os.environ.get(ADMIN_TOKEN_ENV) or "").strip()


_PATH_LOCKS: dict[str, threading.Lock] = {}
_PATH_LOCKS_GUARD = threading.Lock()


def _path_lock(path: str) -> threading.Lock:
    """Trả về khóa riêng cho từng đường dẫn tuyệt đối (dùng chung toàn tiến trình)."""
    key = os.path.abspath(path)
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PATH_LOCKS[key] = lock
        return lock


def _read_json_file(path: str, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as exc:
        raise ValueError(f"Không đọc được JSON {path}: {exc}") from exc


def _atomic_write_json(path: str, data: Any) -> None:
    """Ghi JSON nguyên tử: tệp tạm duy nhất + fsync + os.replace.

    ``ThreadingHTTPServer`` phục vụ mọi request trong cùng một tiến trình, nên tên
    tệp tạm kiểu ``f"{path}.tmp.{os.getpid()}"`` từng khiến hai request ghi đồng
    thời đè lên nhau và tạo JSON hỏng. Mỗi lần ghi giờ có tên tạm riêng do
    ``tempfile.NamedTemporaryFile`` cấp, và mọi lần ghi cùng một đường dẫn được
    tuần tự hóa bằng ``threading.Lock`` theo đường dẫn tuyệt đối.
    """
    target_dir = os.path.dirname(os.path.abspath(path)) or "."
    tmp_name: str | None = None
    with _path_lock(path):
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=target_dir,
                prefix=".tmp_json_",
                suffix=".tmp",
                delete=False,
            ) as f:
                tmp_name = f.name
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, path)
            tmp_name = None
        finally:
            if tmp_name:
                try:
                    os.remove(tmp_name)
                except OSError:
                    _log.debug("Không xoá được file JSON tạm %s", tmp_name, exc_info=True)


def update_shop_item(
    category: str,
    item_id: str,
    changes: dict[str, Any],
    *,
    path: str | None = None,
) -> dict[str, Any]:
    """Cập nhật một vật phẩm trong shop_items.json (chỉ các trường an toàn)."""
    if not isinstance(changes, dict) or not changes:
        raise ValueError("`changes` phải là object JSON không rỗng.")
    target = path or SHOP_ITEMS_FILE
    data = _read_json_file(target, {})
    if not isinstance(data, dict):
        raise ValueError("shop_items.json phải là JSON object.")
    items = data.get(category)
    if not isinstance(items, list):
        raise ValueError(f"Không có nhóm vật phẩm `{category}`.")
    picked = None
    for item in items:
        if isinstance(item, dict) and str(item.get("id", "")) == str(item_id):
            picked = item
            break
    if picked is None:
        raise ValueError(f"Không tìm thấy vật phẩm `{item_id}` trong nhóm `{category}`.")

    clean: dict[str, Any] = {}
    for key, val in changes.items():
        if key in _SHOP_PRICE_FIELDS:
            if isinstance(val, bool) or not isinstance(val, int):
                raise ValueError(f"`{key}` phải là số nguyên.")
            if val < 0 or val > 1_000_000_000:
                raise ValueError(f"`{key}` phải nằm trong 0..1.000.000.000.")
            clean[key] = val
        elif key == "weight":
            if isinstance(val, bool) or not isinstance(val, int) or not 1 <= val <= 100:
                raise ValueError("`weight` phải là số nguyên 1..100.")
            clean[key] = val
        elif key == "enabled":
            if not isinstance(val, bool):
                raise ValueError("`enabled` phải là true/false.")
            clean[key] = val
        elif key in _SHOP_TEXT_LIMITS:
            if not isinstance(val, str):
                raise ValueError(f"`{key}` phải là chuỗi.")
            text = val.strip()
            if not text or len(text) > _SHOP_TEXT_LIMITS[key]:
                raise ValueError(f"`{key}` phải có 1..{_SHOP_TEXT_LIMITS[key]} ký tự.")
            clean[key] = text
        else:
            raise ValueError(f"Trường `{key}` không được phép sửa qua Dashboard.")

    picked.update(clean)
    _atomic_write_json(target, data)
    return dict(picked)


def _approved_sticker_names(media_path: str | None = None) -> set[str]:
    data = _read_json_file(media_path or EMOTION_MEDIA_FILE, {"emotions": {}})
    approved: set[str] = set()
    for entry in (data.get("emotions") or {}).values():
        if not isinstance(entry, dict):
            continue
        for val in entry.get("stickers") or []:
            approved.add(os.path.basename(str(val)))
    return approved


def list_sticker_files(
    *,
    state: str = "pending",
    folder: str | None = None,
    media_path: str | None = None,
) -> list[str]:
    """Liệt kê sticker trong custom_media/stickers theo trạng thái duyệt."""
    if state not in ("pending", "approved", "all"):
        raise ValueError("`state` phải là pending/approved/all.")
    base = folder or os.path.join(CUSTOM_MEDIA_DIR, "stickers")
    if not os.path.isdir(base):
        return []
    approved = _approved_sticker_names(media_path)
    files = sorted(
        fn for fn in os.listdir(base)
        if fn.lower().endswith(STICKER_EXTS) and os.path.isfile(os.path.join(base, fn))
    )
    if state == "approved":
        return [fn for fn in files if fn in approved]
    if state == "pending":
        return [fn for fn in files if fn not in approved]
    return files


def approve_sticker(
    filename: str,
    emotion: str,
    *,
    folder: str | None = None,
    media_path: str | None = None,
) -> dict[str, Any]:
    """Thêm sticker đã thu thập vào emotion_media.json để bot dùng khi trả lời."""
    name = os.path.basename(str(filename or "").strip())
    if not name or name != str(filename or "").strip():
        raise ValueError("`filename` phải là tên tệp, không kèm đường dẫn.")
    if not name.lower().endswith(STICKER_EXTS):
        raise ValueError("Chỉ duyệt được tệp ảnh sticker.")
    base = folder or os.path.join(CUSTOM_MEDIA_DIR, "stickers")
    if not os.path.isfile(os.path.join(base, name)):
        raise ValueError(f"Không tìm thấy sticker `{name}`.")
    target = media_path or EMOTION_MEDIA_FILE
    data = _read_json_file(target, {"settings": {}, "emotions": {}})
    emotions = data.get("emotions")
    if not isinstance(emotions, dict) or not emotions:
        raise ValueError("emotion_media.json chưa có mục `emotions`.")
    emo = str(emotion or "").strip().lower()
    if emo not in emotions:
        raise ValueError(f"`emotion` phải là một trong: {', '.join(sorted(emotions))}.")
    entry = emotions.setdefault(emo, {"keywords": [], "reactions": [], "inline_emojis": [], "gifs": [], "stickers": []})
    stickers = entry.setdefault("stickers", [])
    if name in stickers:
        return {"filename": name, "emotion": emo, "changed": False}
    stickers.append(name)
    _atomic_write_json(target, data)
    return {"filename": name, "emotion": emo, "changed": True}


def list_backups(backup_dir: str | None = None) -> list[str]:
    bdir = DEFAULT_BACKUP_DIR if backup_dir is None else backup_dir
    if not os.path.isdir(bdir):
        return []
    return sorted(
        (f for f in os.listdir(bdir) if f.endswith(".db")),
        reverse=True,
    )


def _fsync_path(path: str) -> None:
    """Ép dữ liệu tệp xuống đĩa (best-effort, không làm hỏng luồng phục hồi)."""
    try:
        with open(path, "rb") as fh:
            os.fsync(fh.fileno())
    except OSError:
        _log.debug("Không fsync được %s", path, exc_info=True)


def _fsync_dir(path: str) -> None:
    """fsync thư mục chứa tệp vừa rename (bền vững mục tin cậy)."""
    if os.name == "nt":  # pragma: no cover
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        _log.debug("Không fsync được thư mục %s", path, exc_info=True)
    finally:
        os.close(fd)


def _integrity_ok(path: str) -> bool:
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5) as conn:
            row = conn.execute("PRAGMA integrity_check;").fetchone()
    except sqlite3.Error:
        return False
    return bool(row and str(row[0]).lower() == "ok")


def restore_backup(
    filename: str,
    *,
    backup_dir: str | None = None,
    db_path: str | None = None,
    lock_path: str | None = None,
) -> dict[str, Any]:
    """Phục hồi DB từ snapshot .db đã kiểm tra integrity_check.

    Từ chối (``RestoreBlocked``) khi bot còn đang chạy — nhận biết qua tệp cờ
    ``bot_running.lock`` — trừ khi quản trị viên bật ``DASHBOARD_MAINTENANCE_MODE``.
    Ghi đè tệp SQLite trong lúc bot còn giữ kết nối WAL sẽ làm hỏng dữ liệu.
    """
    name = os.path.basename(str(filename or "").strip())
    if not name or name != str(filename or "").strip() or not name.endswith(".db"):
        raise ValueError("`filename` phải là tên snapshot .db trong thư mục backups.")
    bdir = DEFAULT_BACKUP_DIR if backup_dir is None else backup_dir
    src = os.path.join(bdir, name)
    if not os.path.isfile(src):
        raise ValueError(f"Không tìm thấy snapshot `{name}`.")
    dst = db_path or DB_PATH
    flag = lock_path or bot_lock.lock_path(db_path)
    if bot_lock.is_running(flag) and not bot_lock.maintenance_mode():
        raise RestoreBlocked(
            "Bot vẫn đang chạy (thấy tệp cờ "
            f"{flag}). Hãy dừng tiến trình bot rồi thử lại, hoặc đặt "
            f"{bot_lock.MAINTENANCE_ENV}=1 nếu đã chuyển hệ thống sang chế độ bảo trì."
        )
    try:
        with sqlite3.connect(f"file:{src}?mode=ro", uri=True) as conn:
            row = conn.execute("PRAGMA integrity_check").fetchone()
    except sqlite3.Error as exc:
        raise ValueError(f"Snapshot hỏng hoặc không phải SQLite: {exc}") from exc
    if not row or str(row[0]).lower() != "ok":
        raise ValueError(f"integrity_check thất bại: {row[0] if row else 'unknown'}")
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    tmp = f"{dst}.restore.tmp"
    try:
        shutil.copyfile(src, tmp)
        # fsync trước khi rename: nếu tiến trình/máy chết ngay sau os.replace, tệp DB mới
        # có thể rỗng/thiếu trang trong khi bản cũ đã bị thay thế.
        _fsync_path(tmp)
        # Xoá WAL/SHM TRƯỚC khi thay tệp DB. Nếu xoá sau, một khung WAL cũ còn sót lại sẽ
        # được SQLite replay lên DB vừa phục hồi -> "database disk image is malformed"
        # hoặc hồi sinh dữ liệu đã mất.
        for suffix in ("-wal", "-shm"):
            try:
                os.remove(dst + suffix)
            except OSError:
                _log.debug("Không xoá được %s (có thể không tồn tại)", dst + suffix)
        os.replace(tmp, dst)
        _fsync_path(dst)
        _fsync_dir(os.path.dirname(os.path.abspath(dst)))
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                _log.debug("Không xoá được file restore tạm %s", tmp, exc_info=True)
    if not _integrity_ok(dst):
        raise ValueError("Bản phục hồi không vượt qua integrity_check sau khi ghi. Khởi động lại bot và kiểm tra thủ công.")
    return {"restored": name, "requires_restart": True}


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
        _log.debug("Không đọc được bảng stock_market cho overview", exc_info=True)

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
        f"<td>{s['price']:,.0f} Ngân phiếu</td>"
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
    <div class="card"><div class="v">{eco['total_xu']:,}</div><div class="k">Tổng Ngân phiếu lưu hành</div></div>
    <div class="card"><div class="v">{eco['total_kct']:,}</div><div class="k">Tổng Văn ngọc nạp lưu hành</div></div>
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



# ==============================================================================
# PROMETHEUS /metrics (T12b)
# ==============================================================================
_PROCESS_START_TS = time.time()


def _file_size(path: str) -> int:
    try:
        return int(os.path.getsize(path))
    except OSError:
        return 0


def _rss_bytes() -> int:
    try:
        with open("/proc/self/status", encoding="ascii", errors="replace") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        _log.debug("Không đọc được VmRSS cho /metrics", exc_info=True)
    return 0


def collect_prometheus_metrics() -> str:
    """Sinh text exposition định dạng Prometheus (không phụ thuộc thư viện ngoài)."""
    lines: list[str] = []

    def gauge(name: str, help_text: str, value: float | int) -> None:
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} gauge")
        lines.append(f"{name} {value}")

    gauge("linhlung_up", "Dashboard đang chạy (luôn bằng 1).", 1)
    gauge("linhlung_uptime_seconds", "Số giây kể từ khi tiến trình dashboard khởi động.", round(time.time() - _PROCESS_START_TS, 3))
    gauge("linhlung_db_size_bytes", "Kích thước file SQLite chính.", _file_size(DB_PATH))
    gauge("linhlung_db_wal_bytes", "Kích thước file -wal của SQLite.", _file_size(DB_PATH + "-wal"))
    gauge("linhlung_process_rss_bytes", "RSS của tiến trình (đọc từ /proc/self/status).", _rss_bytes())

    try:
        from core.ai_engine import get_ai_metrics, get_api_key_health

        ai = get_ai_metrics()
        keys = get_api_key_health()
        gauge("linhlung_ai_calls_total", "Tổng số lần gọi Gemini thành công (đã có phản hồi).", int(ai["ai_calls_total"]))
        gauge("linhlung_ai_latency_ms_count", "Số mẫu độ trễ Gemini.", int(ai["ai_latency_ms_count"]))
        gauge("linhlung_ai_latency_ms_sum", "Tổng độ trễ Gemini (ms).", round(float(ai["ai_latency_ms_sum"]), 3))
        gauge("linhlung_ai_circuit_open", "1 nếu toàn bộ pool API key đang cooldown.", 1 if ai["ai_circuit_open"] else 0)
        gauge("linhlung_ai_keys_total", "Số API key đã biết.", int(keys.get("total", 0)))
        gauge("linhlung_ai_keys_cooling", "Số API key đang cooldown.", int(keys.get("cooling", 0)))
    except Exception:  # noqa: BLE001 - /metrics không được phép làm sập dashboard
        _log.debug("Không thu được số liệu AI cho /metrics", exc_info=True)
        gauge("linhlung_ai_metrics_available", "1 nếu module AI khả dụng.", 0)

    try:
        st = collect_health_status()
        gauge("linhlung_schema_version", "Schema version hiện tại của DB.", int(st.get("schema_version", 0)))
        gauge("linhlung_healthy", "1 nếu health check tổng thể OK.", 1 if st.get("healthy") else 0)
    except Exception:  # noqa: BLE001
        _log.debug("Không thu được health cho /metrics", exc_info=True)

    return "\n".join(lines) + "\n"


class DashboardHandler(BaseHTTPRequestHandler):
    """HTTP handler: trả JSON/HTML/PNG kèm security headers, rate limit & audit log."""

    server_version = "LinhLungDashboard/1.0"
    sys_version = ""
    # Chặn slowloris: mặc định BaseHTTPRequestHandler không có timeout nên một client
    # giữ kết nối mãi sẽ ghim 1 thread của ThreadingHTTPServer.
    timeout = 20

    def log_message(self, fmt: str, *args: Any) -> None:
        _log.info("[DASHBOARD] %s - %s", self.address_string(), fmt % args)

    # ------------------------------------------------------------------ tiện ích
    def _client_ip(self) -> str:
        try:
            return str(self.client_address[0])
        except (IndexError, TypeError):  # pragma: no cover - socket lạ
            return "unknown"

    def _send_bytes(
        self,
        code: int,
        content_type: str,
        raw: bytes,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if content_type.startswith("text/html"):
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                "script-src 'none'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            )
        for key, val in (extra_headers or {}).items():
            self.send_header(key, val)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def _send_json(self, code: int, payload: dict[str, Any], *, request_id: str | None = None) -> None:
        if request_id:
            payload = {**payload, "request_id": request_id}
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(code, "application/json; charset=utf-8", raw)

    def _audit(self, action: str, outcome: str, details: str = "") -> None:
        """Ghi audit_logs cho mọi thao tác ghi qua API quản trị."""
        detail = f"{details} | ip={self._client_ip()} | outcome={outcome}"[:500]
        try:
            log_admin_audit("dashboard", "dashboard", self._client_ip(), action, detail)
        except (sqlite3.Error, OSError) as exc:  # pragma: no cover - audit không được làm sập request
            _log.info("%s", f"[DASHBOARD] Không ghi được audit cho {action}: {exc}")

    def _rate_limited(self) -> bool:
        if _rate_limit_hit(self._client_ip()):
            _log.info("[DASHBOARD] Chặn brute-force token từ %s", self._client_ip())
            self._send_json(
                429,
                {
                    "error": (
                        f"Quá nhiều lần nhập sai {ADMIN_TOKEN_ENV}. Thử lại sau "
                        f"{int(_admin_lockout_sec())} giây."
                    )
                },
                request_id=_new_request_id(),
            )
            return True
        return False

    def _require_admin(self) -> bool:
        """Xác thực token quản trị (constant-time). Trả False nếu đã gửi lỗi."""
        if self._rate_limited():
            return False
        expected = _admin_token()
        supplied = (self.headers.get("X-Admin-Token") or "").strip()
        auth = (self.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            supplied = auth[7:].strip()
        if not expected:
            self._send_json(403, {"error": f"API ghi bị tắt: chưa đặt {ADMIN_TOKEN_ENV}."})
            return False
        try:
            token_ok = bool(supplied) and hmac.compare_digest(expected, supplied)
        except TypeError:
            # hmac.compare_digest chỉ nhận chuỗi ASCII; header chứa ký tự Unicode sẽ ném
            # TypeError và làm rơi cả request (500). Coi đó là token sai.
            token_ok = False
        if not token_ok:
            _register_token_failure(self._client_ip())
            self._send_json(401, {"error": "Unauthorized"})
            return False
        _reset_token_failures(self._client_ip())
        return True

    def _read_json_body(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send_json(400, {"error": "Content-Length không hợp lệ."})
            return None
        if length <= 0 or length > MAX_ADMIN_BODY_BYTES:
            self._send_json(400, {"error": f"Body phải có 1..{MAX_ADMIN_BODY_BYTES} byte."})
            return None
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_json(400, {"error": "Body phải là JSON UTF-8 hợp lệ."})
            return None
        if not isinstance(payload, dict):
            self._send_json(400, {"error": "Body phải là JSON object."})
            return None
        return payload

    def _server_error(self, exc: BaseException, action: str) -> None:
        """Ghi traceback đầy đủ vào log máy chủ, chỉ trả request_id cho client."""
        rid = _new_request_id()
        _log.error("[DASHBOARD] %s thất bại (request_id=%s)", action, rid, exc_info=exc)
        self._audit(action, "error", f"request_id={rid} lỗi={type(exc).__name__}")
        self._send_json(
            500,
            {"error": "Lỗi máy chủ khi xử lý yêu cầu. Xem log máy chủ theo request_id."},
            request_id=rid,
        )

    def _close_request_connections(self) -> None:
        """Đóng connection SQLite thread-local của request vừa xong.

        ``ThreadingHTTPServer`` tạo thread mới cho mỗi kết nối; pool thread-local
        không tự giải phóng nên mỗi request sẽ giữ 1 fd + page cache đến hết đời
        tiến trình. Gọi trong ``finally`` sau khi response đã ghi xong.
        """
        try:
            close_thread_connections()
        except Exception:  # noqa: BLE001 - không được làm hỏng response đã gửi
            _log.warning("[DASHBOARD] Không đóng được connection SQLite của request", exc_info=True)

    # ---------------------------------------------------------------- POST admin
    def do_POST(self) -> None:  # noqa: N802
        try:
            self._handle_post()
        finally:
            self._close_request_connections()

    def _handle_post(self) -> None:
        path = urlparse(self.path).path
        if not path.startswith("/api/admin/"):
            self._send_json(404, {"error": "Not found"})
            return
        if not self._require_admin():
            return
        payload = self._read_json_body()
        if payload is None:
            return
        action = _ADMIN_WRITE_ACTIONS.get(path)
        try:
            if path == "/api/admin/shop":
                raw_changes = payload.get("changes")
                changes: dict[str, Any] = raw_changes if isinstance(raw_changes, dict) else {}
                category = str(payload.get("category") or "")
                item_id = str(payload.get("item_id") or "")
                item = update_shop_item(category, item_id, changes)
                self._audit("dashboard_shop_update", "ok", f"{category}/{item_id} {sorted(changes)}")
                self._send_json(200, {"ok": True, "item": item})
                return
            if path == "/api/admin/stickers/approve":
                filename = str(payload.get("filename") or "")
                emotion = str(payload.get("emotion") or "")
                res = approve_sticker(filename, emotion)
                self._audit("dashboard_sticker_approve", "ok", f"{filename} -> {emotion}")
                self._send_json(200, {"ok": True, **res})
                return
            if path == "/api/admin/restore":
                filename = str(payload.get("filename") or "")
                res = restore_backup(filename)
                self._audit("dashboard_restore", "ok", f"restored={filename}")
                self._send_json(200, {"ok": True, **res})
                return
        except ValueError as exc:
            self._audit(action or "dashboard_write", "invalid", str(exc))
            self._send_json(400, {"error": str(exc)})
            return
        except RestoreBlocked as exc:
            self._audit(action or "dashboard_restore", "blocked", str(exc))
            self._send_json(409, {"error": str(exc)})
            return
        except (OSError, sqlite3.Error) as exc:
            self._server_error(exc, action or "dashboard_write")
            return
        self._send_json(404, {"error": "Not found"})

    def do_GET(self) -> None:  # noqa: N802
        try:
            self._handle_get()
        finally:
            self._close_request_connections()

    def _handle_get(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/health":
            st = collect_health_status()
            self._send_json(200 if st["healthy"] else 503, st)
            return
        if path == "/metrics":
            body = collect_prometheus_metrics().encode("utf-8")
            self._send_bytes(200, "text/plain; version=0.0.4; charset=utf-8", body)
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
            try:
                png = render_weekly_stock_chart_png(m_chart.group(1), days=7)
            except (OSError, ValueError, RuntimeError) as exc:
                self._send_json(500, {"error": f"Không vẽ được biểu đồ: {exc}"})
                return
            self._send_bytes(200, "image/png", png)
            return

        if path == "/api/admin/stickers":
            if not self._require_admin():
                return
            state = (qs.get("state") or ["pending"])[0]
            try:
                files = list_sticker_files(state=state)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            self._send_json(200, {"state": state, "files": files})
            return

        if path == "/":
            q = (qs.get("q") or [""])[0].strip()
            hits = search_fts(q, limit=10) if q else []
            raw = render_dashboard_html(build_overview_data(), search_q=q, search_hits=hits).encode("utf-8")
            self._send_bytes(200, "text/html; charset=utf-8", raw)
            return

        self._send_json(404, {"error": "Not found"})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chạy Web Dashboard nội bộ cho Linh Lung Bot")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args(argv)
    host = (args.host or "").strip()
    if host not in ("127.0.0.1", "::1", "localhost") and (os.environ.get(ALLOW_ANY_BIND_ENV) or "").strip() != "1":
        _log.error(
            "[DASHBOARD] Từ chối bind %r: chỉ cho phép loopback. "
            "Đặt %s=1 nếu cổng đã được giới hạn 127.0.0.1 (ví dụ trong Docker).",
            host,
            ALLOW_ANY_BIND_ENV,
        )
        return 2
    server = ThreadingHTTPServer((host, args.port), DashboardHandler)
    _log.info("[DASHBOARD] Listening on http://%s:%s", host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        _log.info("[DASHBOARD] Nhận Ctrl+C, đang dừng server")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
