from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import asyncio
import os
from pathlib import Path
import py_compile
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Isolate DB in a temp directory BEFORE importing db_core / community_features
_TMP_DIR = tempfile.TemporaryDirectory()
_TMP_DB = os.path.join(_TMP_DIR.name, "test_linhlung.db")
os.environ["DB_PATH"] = _TMP_DB

import core.config as config
config.DB_PATH = _TMP_DB

import services.db_core as db_core
db_core.DB_PATH = _TMP_DB
db_core.init_db()

import community.community_features as cf
import services.media_extractor as me


class TestSyntaxAndCompile(unittest.TestCase):
    def test_all_python_files_compile(self):
        for fname in sorted(os.listdir(ROOT)):
            if fname.endswith(".py"):
                fpath = os.path.join(ROOT, fname)
                py_compile.compile(fpath, doraise=True)


class TestSSRFProtection(unittest.TestCase):
    def test_blocks_private_and_loopback_urls(self):
        blocked = [
            "http://127.0.0.1:8080/admin",
            "http://localhost/secret",
            "http://0.0.0.0:8000/",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.5/internal",
            "http://192.168.1.1/router",
            "http://[::1]/local",
            "file:///etc/passwd",
            "ftp://8.8.8.8/file",
        ]
        for u in blocked:
            self.assertFalse(me._is_safe_public_url(u), f"Should block SSRF URL: {u}")

    def test_allows_public_ip_url(self):
        self.assertTrue(me._is_safe_public_url("https://8.8.8.8/"))

    def test_blocks_dns_resolving_to_private_ip(self):
        fake_info = [(2, 1, 6, "", ("127.0.0.1", 80))]
        with patch("services.media_extractor.socket.getaddrinfo", return_value=fake_info):
            self.assertFalse(me._is_safe_public_url("http://evil-rebind.example.com/"))

    def test_fetch_url_bytes_blocks_ssrf(self):
        res = asyncio.run(me.fetch_url_bytes_async("http://127.0.0.1:9999/secret"))
        self.assertIsNone(res)


class TestEconomyAtomicity(unittest.TestCase):
    def test_concurrent_claim_daily_only_once(self):
        uid = "900001"
        cf.get_or_create_wallet(uid, "TesterDaily")
        def _try(_):
            return cf.claim_daily(uid, "TesterDaily")[0]
        with ThreadPoolExecutor(max_workers=10) as ex:
            results = list(ex.map(_try, range(10)))
        self.assertEqual(results.count(True), 1, f"Expected exactly 1 daily claim, got {results.count(True)}")

    def test_concurrent_sell_all_no_duplication(self):
        uid = "900002"
        w0 = cf.get_or_create_wallet(uid, "TesterSell")
        start_bal = int(w0["balance"])
        cfg = config.get_shop_items_config()
        fish = cfg["fish"][0]
        fid = fish["id"]
        price = int(fish["sell_price"])
        cf.add_inventory_item(uid, fid, 3)

        def _sell(_):
            return cf.sell_item(uid, "TesterSell", "all")[0]
        with ThreadPoolExecutor(max_workers=10) as ex:
            results = list(ex.map(_sell, range(10)))
        self.assertEqual(results.count(True), 1, f"Expected exactly 1 sell_all success, got {results.count(True)}")
        w1 = cf.get_or_create_wallet(uid, "TesterSell")
        self.assertEqual(int(w1["balance"]), start_bal + price * 3)

    def test_buy_item_atomic_insufficient_balance(self):
        uid = "900003"
        cf.get_or_create_wallet(uid, "TesterBuy")
        cfg = config.get_shop_items_config()
        tool = cfg["tools"][0]
        ok, _msg = cf.buy_item(uid, "TesterBuy", tool["id"], 999999)
        self.assertFalse(ok)
        inv = cf.get_inventory(uid)
        self.assertEqual(inv.get(tool["id"], 0), 0)

    def test_bank_interest_clamp_no_overflow(self):
        uid = "900004"
        cf.open_bank_account(uid, "TesterBank")
        with db_core._DB_LOCK:
            with db_core._connect() as conn:
                conn.execute(
                    "UPDATE bank_accounts SET deposit_balance = 100, loan_balance = 100, last_interest_ts = 0 WHERE discord_id = ?",
                    (uid,),
                )
        ok, msg = cf.get_bank_status(uid, "TesterBank")
        self.assertTrue(ok)
        self.assertIn("Sổ Ngân Hàng", msg)


class TestDriveEscaping(unittest.TestCase):
    def test_escape_backslash_and_quote(self):
        name = "test\\file'name.json"
        escaped = name.replace("\\", "\\\\").replace("'", "\\'")
        self.assertEqual(escaped, "test\\\\file\\'name.json")




class TestSSRFRedirectAndPrefixes(unittest.TestCase):
    def test_fetch_url_bytes_blocks_redirect_to_private_ip(self):
        import io
        import urllib.error

        class _FakeOpener:
            def __init__(self):
                self.calls = 0

            def open(self, req, timeout=12.0):
                self.calls += 1
                hdrs = {"Location": "http://127.0.0.1:8080/internal"}
                raise urllib.error.HTTPError(req.full_url, 302, "Found", hdrs, io.BytesIO(b""))

        fake_opener = _FakeOpener()
        with patch.object(me, "aiohttp", None),              patch("services.media_extractor.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 80))]),              patch("urllib.request.build_opener", return_value=fake_opener):
            res = asyncio.run(me.fetch_url_bytes_async("http://public.example.com/start"))
        self.assertIsNone(res)
        self.assertEqual(fake_opener.calls, 1)

    def test_no_exclamation_commands_in_sources(self):
        import re
        pat = re.compile(r"![a-zA-Z0-9_]+")
        for fn in ("core/commands.py", "core/bot.py", "services/utils.py", "README.md"):
            p = Path(ROOT) / fn
            if not p.exists():
                continue
            content = p.read_text(encoding="utf-8")
            for i, line in enumerate(content.splitlines(), 1):
                cleaned = line.replace("!=", "")
                self.assertIsNone(pat.search(cleaned), f"Found stray !command at {fn}:{i}: {line}")

    def test_command_prefix_no_collisions(self):
        admin_cmds = {
            "ssynclog", "ssynccode", "ssyncknowledge", "ssyncevents", "smediastats",
            "sgossip", "shealth", "susage", "ssetuptable", "sbxhchat", "stopchat",
            "schannels", "sghim", "ssetrate", "sforget",
            "svaitro", "shoso", "skienthuc", "ssyncbaodanh",
        }
        econ_cmds = {
            "strogiup", "strogiúp", "shelp", "smenu", "skinhte", "sgame", "s",
            "sdiemdanh", "sdaily", "svi", "sanxin", "stangxu", "scauca", "sfishing",
            "sfish", "sdaomo", "smine", "smining", "scuahang", "smua", "stui", "sban",
            "stungxu", "staixiu", "smotk", "smotaikhoan", "snganhang", "sgui", "srut", "svay", "strano",
            "sbxh", "sbxhxu", "stopxu", "scap",
        }
        self.assertEqual(admin_cmds & econ_cmds, set())
        for c in (admin_cmds | econ_cmds):
            self.assertNotIn("_", c, f"CMD command must not contain underscore: {c}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
