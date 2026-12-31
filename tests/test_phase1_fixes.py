from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import json
import os
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from services import db_core
from core import memory_engine
from economy import job_ui


class TestPhase1Fixes(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_phase1.db")
        self.snap_path = os.path.join(self.tmpdir.name, "snapshot.json")
        self._p1 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p1.start()
        db_core.init_db()

    def tearDown(self):
        self._p1.stop()
        self.tmpdir.cleanup()

    def test_refund_stale_pending_bets_all_currencies(self):
        """T06: hoàn cược dở dang cho đủ 5 loại tiền, chỉ bỏ qua loại không hợp lệ."""
        old_ts = time.time() - 300.0
        rows = [
            ("r_np", "taixiu", "2001", "UserNp", 500, "nganphieu"),
            ("r_xu", "baucua", "2002", "UserXu", 7, "xu"),
            ("r_vnk", "custom", "2003", "UserVnk", 11, "vanngockhoa"),
            ("r_vnm", "custom", "2004", "UserVnm", 13, "vanngocmay"),
            ("r_vnn", "baucua", "2005", "UserVnn", 25, "vanngocnap"),
            ("r_legacy", "taixiu", "2006", "UserLegacy", 3, "ticket"),
            ("r_bad", "unknown", "2007", "UserBad", 10, "credits"),
        ]
        with db_core._DB_LOCK:
            with db_core._connect() as conn:
                for rid, gtype, uid, name, amt, curr in rows:
                    conn.execute(
                        "INSERT INTO pending_bets (round_id, game_type, discord_id, display_name, amount, currency, created_ts) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (rid, gtype, uid, name, amt, curr, old_ts),
                    )

        refunded = db_core.refund_stale_pending_bets(max_age_sec=120.0)
        self.assertEqual(len(refunded), 6)  # 5 key mới + 1 key cũ "ticket"
        by_round = {r["round_id"]: r for r in refunded}
        self.assertEqual(by_round["r_np"]["currency"], "nganphieu")
        self.assertEqual(by_round["r_xu"]["currency"], "xu")
        self.assertEqual(by_round["r_vnk"]["currency"], "vanngockhoa")
        self.assertEqual(by_round["r_vnm"]["currency"], "vanngocmay")
        self.assertEqual(by_round["r_vnn"]["currency"], "vanngocnap")
        self.assertEqual(by_round["r_legacy"]["currency"], "xu")
        self.assertEqual(by_round["r_np"]["amount"], 500)

        with db_core._connect() as conn:
            w = conn.execute(
                "SELECT balance, tickets, kct, orbs, rubies FROM economy_wallets WHERE discord_id='2001'"
            ).fetchone()
            self.assertEqual(int(w["balance"]), 500)
            w2 = conn.execute(
                "SELECT tickets FROM economy_wallets WHERE discord_id='2002'"
            ).fetchone()
            w6 = conn.execute("SELECT tickets FROM economy_wallets WHERE discord_id='2006'").fetchone()
            gs = conn.execute("SELECT tickets FROM game_stats WHERE discord_id='2002'").fetchone()
            w3 = conn.execute("SELECT kct FROM economy_wallets WHERE discord_id='2005'").fetchone()
            w4 = conn.execute("SELECT orbs FROM economy_wallets WHERE discord_id='2003'").fetchone()
            w5 = conn.execute("SELECT rubies FROM economy_wallets WHERE discord_id='2004'").fetchone()
            left = conn.execute("SELECT currency FROM pending_bets").fetchall()
        self.assertEqual(int(w2["tickets"]), 7)
        self.assertEqual(int(w6["tickets"]), 3)  # pending_bet ghi key cũ "ticket" vẫn hoàn đúng
        self.assertEqual(int(gs["tickets"]), 7)  # Xu đồng bộ sang game_stats
        self.assertEqual(int(w3["kct"]), 25)
        self.assertEqual(int(w4["orbs"]), 11)
        self.assertEqual(int(w5["rubies"]), 13)
        self.assertEqual([r["currency"] for r in left], ["credits"])

    def test_snapshot_merge_and_drop_warning(self):
        existing = [
            {"category": "ky_ngo", "subject": f"S{i}", "content": f"old_{i}"}
            for i in range(10)
        ]
        with open(self.snap_path, "w", encoding="utf-8") as f:
            json.dump(existing, f, ensure_ascii=False)

        new_db_items = [
            {"category": "ky_ngo", "subject": "S0", "content": "new_0"},
            {"category": "nhan_gian", "subject": "N1", "content": "new_n1"},
        ]
        with patch.object(memory_engine, "list_knowledge", return_value=new_db_items):
            with self.assertLogs("linhlung.memory_engine", level="WARNING") as cm:
                out = memory_engine.export_knowledge_snapshot(self.snap_path)
        self.assertEqual(out, self.snap_path)
        self.assertTrue(any(">20%" in msg for msg in cm.output))

        with open(self.snap_path, "r", encoding="utf-8") as f:
            merged = json.load(f)
        by_key = {(x["category"], x["subject"]): x["content"] for x in merged}
        self.assertEqual(len(by_key), 11)
        self.assertEqual(by_key[("ky_ngo", "S0")], "new_0")
        self.assertEqual(by_key[("ky_ngo", "S9")], "old_9")
        self.assertEqual(by_key[("nhan_gian", "N1")], "new_n1")

    def test_job_decimal_helpers(self):
        self.assertEqual(job_ui._to_dec(None), Decimal("0"))
        self.assertEqual(job_ui._to_dec("NaN"), Decimal("0"))
        self.assertEqual(job_ui._to_dec("invalid"), Decimal("0"))
        self.assertEqual(job_ui._q2(Decimal("1.005")), Decimal("1.01"))
        self.assertEqual(job_ui._q2(Decimal("2.675")), Decimal("2.68"))
        self.assertEqual(job_ui._q2(Decimal("10.1") + Decimal("0.2")), Decimal("10.30"))


    def test_snapshot_normal_delete_does_not_resurrect(self):
        existing = [
            {"category": "ky_ngo", "subject": f"S{i}", "content": f"old_{i}"}
            for i in range(10)
        ]
        with open(self.snap_path, "w", encoding="utf-8") as f:
            json.dump(existing, f, ensure_ascii=False)
        # Drop 1/10 (10% <= 20%): normal legitimate deletion should NOT resurrect S9
        new_db_items = [
            {"category": "ky_ngo", "subject": f"S{i}", "content": f"old_{i}"}
            for i in range(9)
        ]
        with patch.object(memory_engine, "list_knowledge", return_value=new_db_items):
            memory_engine.export_knowledge_snapshot(self.snap_path)
        with open(self.snap_path, "r", encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(len(saved), 9)
        self.assertNotIn(("ky_ngo", "S9"), {(x["category"], x["subject"]) for x in saved})

    def test_backup_split_separates_source_and_media(self):
        import zipfile
        from scripts import backup_split
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "bot"
            (base / "core").mkdir(parents=True)
            (base / "custom_media" / "gifs").mkdir(parents=True)
            (base / "main.py").write_text("print('ok')", encoding="utf-8")
            (base / ".env").write_text("SECRET=1", encoding="utf-8")
            (base / "custom_media" / "gifs" / "big.gif").write_bytes(b"GIF89a" + b"0" * 100)

            src_zip, med_zip = backup_split.create_split_backups(base_dir=base, out_dir=base / "backups")
            self.assertTrue(src_zip.exists())
            self.assertIsNotNone(med_zip)
            self.assertTrue(med_zip.exists())
            with zipfile.ZipFile(src_zip) as zf:
                names = set(zf.namelist())
                self.assertIn("main.py", names)
                self.assertNotIn(".env", names)
                self.assertFalse(any(n.startswith("custom_media/") for n in names))
            with zipfile.ZipFile(med_zip) as zf:
                self.assertEqual(zf.namelist(), ["custom_media/gifs/big.gif"])

    def test_optimize_gifs_find_large_gifs(self):
        from scripts import optimize_gifs
        with tempfile.TemporaryDirectory() as tmp:
            gdir = Path(tmp) / "gifs"
            gdir.mkdir()
            (gdir / "small.gif").write_bytes(b"0" * 1024)
            (gdir / "large.gif").write_bytes(b"0" * (600 * 1024))
            found = optimize_gifs.find_large_gifs(gdir, min_kb=500)
            self.assertEqual([p.name for p in found], ["large.gif"])
            res = optimize_gifs.optimize_gif_dir(gif_dir=gdir, min_kb=500, dry_run=True)
            self.assertEqual(res["found"], 1)
            self.assertEqual(res["optimized"], 0)

if __name__ == "__main__":
    unittest.main()
