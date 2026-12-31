"""Test cho các thao tác ghi có xác thực của Dashboard (Giai đoạn 3)."""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import json
import os
import socket
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import dashboard.app as dash
from shared import bot_lock


def _write_json(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _read_json(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class TestDashboardWriteActions(unittest.TestCase):
    def test_sua_vat_pham_shop_va_tu_choi_truong_la(self):
        with tempfile.TemporaryDirectory() as td:
            shop = os.path.join(td, "shop_items.json")
            _write_json(shop, {"fish": [{"id": "ca_ro", "name": "Cá Rô", "sell_price": 18, "weight": 45}]})
            item = dash.update_shop_item("fish", "ca_ro", {"sell_price": 25, "enabled": False}, path=shop)
            self.assertEqual(item["sell_price"], 25)
            self.assertFalse(item["enabled"])
            saved = _read_json(shop)
            self.assertEqual(saved["fish"][0]["sell_price"], 25)
            with self.assertRaises(ValueError):
                dash.update_shop_item("fish", "ca_ro", {"id": "hack"}, path=shop)
            with self.assertRaises(ValueError):
                dash.update_shop_item("fish", "ca_ro", {"sell_price": -1}, path=shop)
            with self.assertRaises(ValueError):
                dash.update_shop_item("fish", "khong_ton_tai", {"sell_price": 1}, path=shop)

    def test_duyet_sticker_vao_emotion_media(self):
        with tempfile.TemporaryDirectory() as td:
            folder = os.path.join(td, "stickers")
            os.makedirs(folder)
            with open(os.path.join(folder, "happy_abc.png"), "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n" + b"0" * 16)
            media = os.path.join(td, "emotion_media.json")
            _write_json(media, {"settings": {}, "emotions": {"happy": {"stickers": []}}})

            pending = dash.list_sticker_files(state="pending", folder=folder, media_path=media)
            self.assertEqual(pending, ["happy_abc.png"])
            res = dash.approve_sticker("happy_abc.png", "happy", folder=folder, media_path=media)
            self.assertTrue(res["changed"])
            self.assertEqual(_read_json(media)["emotions"]["happy"]["stickers"], ["happy_abc.png"])
            again = dash.approve_sticker("happy_abc.png", "happy", folder=folder, media_path=media)
            self.assertFalse(again["changed"])
            self.assertEqual(
                dash.list_sticker_files(state="pending", folder=folder, media_path=media), []
            )
            with self.assertRaises(ValueError):
                dash.approve_sticker("../happy_abc.png", "happy", folder=folder, media_path=media)
            with self.assertRaises(ValueError):
                dash.approve_sticker("happy_abc.png", "khong_co", folder=folder, media_path=media)

    def test_ghi_json_nguyen_tu_an_toan_da_luong(self):
        """Nhiều thread ghi cùng một tệp: JSON cuối phải hợp lệ, không sót tệp tạm."""
        with tempfile.TemporaryDirectory() as td:
            target = os.path.join(td, "concurrent.json")
            payloads = [{"idx": i, "rows": list(range(40)), "name": f"nguoi-{i}"} for i in range(8)]
            errors: list[BaseException] = []

            def worker(payload: dict) -> None:
                try:
                    for _ in range(8):
                        dash._atomic_write_json(target, payload)
                except OSError as exc:  # pragma: no cover - chỉ chạy khi ghi hỏng
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(p,)) for p in payloads]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)

            self.assertEqual(errors, [])
            self.assertIn(_read_json(target), payloads)
            self.assertEqual([n for n in os.listdir(td) if n.startswith(".tmp_json_")], [])

    def test_phuc_hoi_snapshot_kiem_tra_integrity(self):
        with tempfile.TemporaryDirectory() as td:
            bdir = os.path.join(td, "backups")
            os.makedirs(bdir)
            snap = os.path.join(bdir, "linhlung_db_20260101_000000.db")
            conn = sqlite3.connect(snap)
            conn.execute("CREATE TABLE demo (id INTEGER PRIMARY KEY, v TEXT)")
            conn.execute("INSERT INTO demo (v) VALUES ('ok')")
            conn.commit()
            conn.close()
            db_path = os.path.join(td, "live.db")
            res = dash.restore_backup("linhlung_db_20260101_000000.db", backup_dir=bdir, db_path=db_path)
            self.assertTrue(res["requires_restart"])
            conn = sqlite3.connect(db_path)
            self.assertEqual(conn.execute("SELECT v FROM demo").fetchone()[0], "ok")
            conn.close()
            with self.assertRaises(ValueError):
                dash.restore_backup("../live.db", backup_dir=bdir, db_path=db_path)
            bad = os.path.join(bdir, "bad.db")
            with open(bad, "wb") as f:
                f.write(b"not a sqlite database")
            with self.assertRaises(ValueError):
                dash.restore_backup("bad.db", backup_dir=bdir, db_path=db_path)


class TestDashboardRestoreGuard(unittest.TestCase):
    """T02: chặn phục hồi DB nóng khi bot còn chạy (HTTP 409)."""

    def _make_backup(self, td: str) -> tuple[str, str]:
        bdir = os.path.join(td, "backups")
        os.makedirs(bdir, exist_ok=True)
        snap = os.path.join(bdir, "linhlung_db_20260101_000000.db")
        conn = sqlite3.connect(snap)
        conn.execute("CREATE TABLE demo (id INTEGER PRIMARY KEY, v TEXT)")
        conn.execute("INSERT INTO demo (v) VALUES ('ok')")
        conn.commit()
        conn.close()
        return bdir, os.path.join(td, "live.db")

    def test_chan_khi_bot_dang_chay(self):
        with tempfile.TemporaryDirectory() as td:
            bdir, db_path = self._make_backup(td)
            flag = bot_lock.acquire(os.path.join(td, "bot_running.lock"))
            try:
                with self.assertRaises(dash.RestoreBlocked):
                    dash.restore_backup(
                        "linhlung_db_20260101_000000.db", backup_dir=bdir, db_path=db_path, lock_path=flag
                    )
                self.assertFalse(os.path.exists(db_path), "DB sống không được ghi đè khi bot còn chạy")
            finally:
                bot_lock.release(flag)

    def test_cho_phep_khi_bat_che_do_bao_tri(self):
        with tempfile.TemporaryDirectory() as td:
            bdir, db_path = self._make_backup(td)
            flag = bot_lock.acquire(os.path.join(td, "bot_running.lock"))
            try:
                with patch.dict(os.environ, {bot_lock.MAINTENANCE_ENV: "1"}):
                    res = dash.restore_backup(
                        "linhlung_db_20260101_000000.db", backup_dir=bdir, db_path=db_path, lock_path=flag
                    )
                self.assertTrue(res["requires_restart"])
                conn = sqlite3.connect(db_path)
                self.assertEqual(conn.execute("SELECT v FROM demo").fetchone()[0], "ok")
                conn.close()
            finally:
                bot_lock.release(flag)

    def test_co_lock_chet_thi_van_phuc_hoi_duoc(self):
        with tempfile.TemporaryDirectory() as td:
            bdir, db_path = self._make_backup(td)
            flag = os.path.join(td, "bot_running.lock")
            with open(flag, "w", encoding="utf-8") as f:
                json.dump({"pid": 2**30, "host": socket.gethostname()}, f)
            res = dash.restore_backup(
                "linhlung_db_20260101_000000.db", backup_dir=bdir, db_path=db_path, lock_path=flag
            )
            self.assertTrue(res["restored"].endswith(".db"))


class TestDashboardHTTP(unittest.TestCase):
    def setUp(self):
        dash._reset_rate_limits()

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), dash.DashboardHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def _post(self, path: str, payload: dict, token: str | None):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        if token is not None:
            req.add_header("X-Admin-Token", token)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = json.loads(exc.read().decode("utf-8"))
            exc.close()
            return exc.code, body

    def test_thieu_token_bi_tu_choi(self):
        status, body = self._post("/api/admin/shop", {"category": "fish", "item_id": "x", "changes": {}}, None)
        self.assertIn(status, (401, 403))
        self.assertIn("error", body)

    def test_token_dung_thi_sua_duoc_shop(self):
        with tempfile.TemporaryDirectory() as td:
            shop = os.path.join(td, "shop_items.json")
            _write_json(shop, {"fish": [{"id": "ca_ro", "name": "Cá Rô", "sell_price": 18}]})
            with patch.dict(os.environ, {dash.ADMIN_TOKEN_ENV: "s3cret"}), patch.object(dash, "SHOP_ITEMS_FILE", shop):
                status, body = self._post(
                    "/api/admin/shop",
                    {"category": "fish", "item_id": "ca_ro", "changes": {"sell_price": 99}},
                    "s3cret",
                )
            self.assertEqual(status, 200, body)
            self.assertEqual(body["item"]["sell_price"], 99)

    def test_token_sai_tra_401(self):
        with patch.dict(os.environ, {dash.ADMIN_TOKEN_ENV: "s3cret"}):
            status, _ = self._post(
                "/api/admin/restore",
                {"filename": "x.db"},
                "sai-token",
            )
        self.assertEqual(status, 401)

    def _get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=10) as resp:
            return resp.status, dict(resp.headers), resp.read()

    def test_security_headers_tren_api_va_html(self):
        status, headers, _ = self._get("/api/overview")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertEqual(headers.get("Referrer-Policy"), "no-referrer")

        status, headers, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("Content-Security-Policy", headers)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertTrue(body.startswith(b"<!DOCTYPE html>") or b"<html" in body)

    def test_rate_limit_sai_token_nhieu_lan_tra_429(self):
        with patch.dict(
            os.environ,
            {dash.ADMIN_TOKEN_ENV: "s3cret", dash.MAX_TOKEN_FAILS_ENV: "3", dash.TOKEN_LOCKOUT_ENV: "60"},
        ):
            codes = []
            for _ in range(4):
                status, _ = self._post("/api/admin/shop", {"category": "fish"}, "sai-token")
                codes.append(status)

        self.assertEqual(codes[:3], [401, 401, 401])
        self.assertEqual(codes[3], 429)
        # Token đúng vẫn bị chặn trong thời gian khóa.
        with patch.dict(
            os.environ,
            {dash.ADMIN_TOKEN_ENV: "s3cret", dash.MAX_TOKEN_FAILS_ENV: "3", dash.TOKEN_LOCKOUT_ENV: "60"},
        ):
            status, body = self._post("/api/admin/shop", {"category": "fish"}, "s3cret")
        self.assertEqual(status, 429)
        self.assertIn("error", body)
        # Hết cửa sổ khóa thì đăng nhập lại được.
        dash._reset_rate_limits()

    def test_loi_500_khong_lo_chi_tiet_va_co_request_id(self):
        with patch.dict(os.environ, {dash.ADMIN_TOKEN_ENV: "s3cret"}):
            with patch.object(dash, "update_shop_item", side_effect=OSError("mật-khẩu-nội-bộ")):
                status, body = self._post(
                    "/api/admin/shop", {"category": "fish", "item_id": "x", "changes": {}}, "s3cret"
                )
        self.assertEqual(status, 500)
        self.assertNotIn("mật-khẩu-nội-bộ", json.dumps(body, ensure_ascii=False))
        self.assertIn("request_id", body)
        self.assertTrue(body["request_id"])

    def test_api_ghi_sinh_audit_log(self):
        with tempfile.TemporaryDirectory() as td:
            shop = os.path.join(td, "shop_items.json")
            _write_json(shop, {"fish": [{"id": "ca_ro", "name": "Cá Rô", "sell_price": 18}]})
            with patch.dict(os.environ, {dash.ADMIN_TOKEN_ENV: "s3cret"}), \
                    patch.object(dash, "SHOP_ITEMS_FILE", shop), \
                    patch.object(dash, "log_admin_audit") as audit:
                status, _ = self._post(
                    "/api/admin/shop",
                    {"category": "fish", "item_id": "ca_ro", "changes": {"sell_price": 7}},
                    "s3cret",
                )
        self.assertEqual(status, 200)
        audit.assert_called_once()
        args = audit.call_args.args
        self.assertEqual(args[3], "dashboard_shop_update")
        self.assertIn("fish/ca_ro", args[4])

    def test_restore_qua_http_tra_409_khi_bot_dang_chay(self):
        with tempfile.TemporaryDirectory() as td:
            bdir = os.path.join(td, "backups")
            os.makedirs(bdir)
            snap = os.path.join(bdir, "linhlung_db_20260101_000000.db")
            conn = sqlite3.connect(snap)
            conn.execute("CREATE TABLE demo (id INTEGER PRIMARY KEY)")
            conn.commit()
            conn.close()
            flag = bot_lock.acquire(os.path.join(td, "bot_running.lock"))
            try:
                with patch.dict(os.environ, {dash.ADMIN_TOKEN_ENV: "s3cret"}), \
                        patch.object(dash, "DEFAULT_BACKUP_DIR", bdir), \
                        patch.object(dash, "DB_PATH", os.path.join(td, "live.db")), \
                        patch.object(bot_lock, "lock_path", return_value=flag):
                    status, body = self._post(
                        "/api/admin/restore", {"filename": "linhlung_db_20260101_000000.db"}, "s3cret"
                    )
            finally:
                bot_lock.release(flag)
        self.assertEqual(status, 409, body)
        self.assertIn("Bot vẫn đang chạy", body["error"])


if __name__ == "__main__":
    unittest.main()
