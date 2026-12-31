from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import economy.community_bank as cb
import community.community_features as cf
import services.db_core as db_core
import economy.economy_plus as ep
import economy.job_ui as job_ui


class TestV7Sprint2AndUX(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._db_path = os.path.join(self._tmp.name, "test.db")
        self._db_patch = patch.object(db_core, "DB_PATH", self._db_path)
        self._db_patch.start()
        db_core.init_db()

    def tearDown(self) -> None:
        self._db_patch.stop()
        self._tmp.cleanup()

    def test_all_companies_have_60s_work_cooldown(self) -> None:
        self.assertEqual(ep._WORK_COOLDOWN_SEC, 60.0)
        # B4-03: cache cooldown theo công ty được nạp lazily từ CORPORATIONS["work_cd_sec"].
        ep._work_cooldown_sec("VAPH")
        self.assertEqual(ep._WORK_COOLDOWN_BY_COMPANY.get("VAPH"), 60.0)
        self.assertEqual(len(job_ui.CORPORATIONS), 7)
        for code, info in job_ui.CORPORATIONS.items():
            self.assertEqual(info["work_cd_sec"], 60, code)
            self.assertEqual(info["work_cd"], "1 phút", code)

    def test_scd_includes_swork(self) -> None:
        txt = cf.get_cooldowns_status("9001", "Tester")
        self.assertIn("swork", txt)

    def test_gathering_formats_use_mention_and_subtext(self) -> None:
        uid = "9002"
        ok_f, msg_f = cf.do_fishing(uid, "Jessie")
        self.assertTrue(ok_f)
        self.assertTrue(msg_f.startswith(f"<@{uid}> "))
        self.assertNotIn("\n-# ", msg_f)
        self.assertNotIn("[", msg_f)
        self.assertNotIn("(", msg_f)
        self.assertNotIn("Túi:", msg_f)

        ok_m, msg_m = cf.do_mining(uid, "Jessie")
        self.assertTrue(ok_m)
        self.assertTrue(msg_m.startswith(f"<@{uid}> "))
        self.assertNotIn("\n-# ", msg_m)
        self.assertNotIn("[", msg_m)
        self.assertNotIn("(", msg_m)
        self.assertNotIn("Túi:", msg_m)

        ok_l, msg_l = cf.do_logging(uid, "Jessie")
        self.assertTrue(ok_l)
        self.assertTrue(msg_l.startswith(f"<@{uid}> "))
        self.assertNotIn("\n-# ", msg_l)
        self.assertNotIn("[", msg_l)
        self.assertNotIn("(", msg_l)
        self.assertNotIn("Túi:", msg_l)

        cf.add_inventory_item(uid, "kiem_go", 1)
        ok_h, msg_h = cf.do_hunting(uid, "Jessie")
        self.assertTrue(ok_h)
        self.assertTrue(msg_h.startswith(f"<@{uid}> "))
        self.assertNotIn("\n-# ", msg_h)
        self.assertNotIn("[", msg_h)
        self.assertNotIn("(", msg_h)
        self.assertNotIn("Túi:", msg_h)

    def test_bank_interest_decimal_precision(self) -> None:
        uid = "9003"
        t0 = 1_700_000_000.0
        with db_core._DB_LOCK:
            with db_core._connect() as conn:
                conn.execute(
                    "INSERT INTO bank_accounts (discord_id, display_name, deposit_balance, loan_balance, "
                    "total_interest_earned, last_interest_ts, opened_at, updated_at) "
                    "VALUES (?, ?, 1000, 1000, 0, ?, '2026-01-01', '2026-01-01')",
                    (uid, "Banker", t0),
                )
                acc, days, earned, loan_fee = cb._sync_bank_interest_locked(conn, uid, now_t=t0 + 2 * 86400.0)
        self.assertEqual(days, 2)
        self.assertEqual(earned, 40)     # 1000 * (1.02^2 - 1) = 40.4 -> 40
        self.assertEqual(loan_fee, 103)  # 1000 * (1.05^2 - 1) = 102.5 -> 103 (ROUND_HALF_UP)
        self.assertEqual(acc["deposit_balance"], 1040)
        self.assertEqual(acc["loan_balance"], 1103)

    def test_ci_readme_gitignore_sprint2(self) -> None:
        ci_txt = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertNotIn("|| true", ci_txt)
        readme_txt = Path("README.md").read_text(encoding="utf-8")
        self.assertIn("V7", readme_txt)
        self.assertIn("scripts/*.py", readme_txt)
        gi_txt = Path(".gitignore").read_text(encoding="utf-8")
        self.assertIn("chat_logs/", gi_txt)


if __name__ == "__main__":
    unittest.main()
