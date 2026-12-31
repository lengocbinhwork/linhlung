from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import os
import tempfile
import unittest
from unittest.mock import patch

import core.config as config
import services.db_core as db_core
import economy.economy_plus as ep
import economy.job_ui as job_ui


class TestJobUI(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_job.db")
        self._p1 = patch.object(config, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p1.start()
        self._p2.start()
        db_core.init_db()

    def tearDown(self):
        self._p1.stop()
        self._p2.stop()
        self.tmpdir.cleanup()

    def test_all_seven_companies_configured(self):
        expected = {"VAPH", "SUSI", "NEXT", "ECOS", "LOGX", "MEDX", "WOOD"}
        self.assertEqual(set(job_ui.CORPORATIONS.keys()), expected)
        for code, info in job_ui.CORPORATIONS.items():
            self.assertGreater(info["fee_orbs"], 0, code)
            self.assertGreater(info["probation_hours"], 0, code)
            self.assertGreater(info["work_cd_sec"], 0, code)
            self.assertGreaterEqual(len(info["contracts"]), 2, code)

    def test_eligibility_checks_orbs_and_rival_stock(self):
        ep.add_currency("u1", "Alice", "nganphieu", 2_000_000)
        # Missing 15 Orbs
        ok, checks, _ = job_ui.check_application_eligibility("u1", "VAPH")
        self.assertFalse(ok)
        self.assertTrue(any((not flag) and "15" in txt for flag, txt in checks))

        # Give 30 Orbs but buy rival SUSI stock
        ep.add_currency("u1", "Alice", "vanngockhoa", 30)
        ep.buy_stock("u1", "Alice", "SUSI", 5)
        ok2, checks2, _ = job_ui.check_application_eligibility("u1", "VAPH")
        self.assertFalse(ok2)
        self.assertTrue(any((not flag) and "SUSI" in txt for flag, txt in checks2))

        # Sell rival SUSI stock -> eligible!
        ep.sell_stock("u1", "Alice", "SUSI", 5)
        ok3, _, _ = job_ui.check_application_eligibility("u1", "VAPH")
        self.assertTrue(ok3)

    def test_susi_rival_and_fee(self):
        ep.add_currency("u2", "Bob", "nganphieu", 2_000_000)
        ep.add_currency("u2", "Bob", "vanngockhoa", 10)
        # SUSI rejects holders of rival VAPH stock
        ep.buy_stock("u2", "Bob", "VAPH", 2)
        ok, checks, _ = job_ui.check_application_eligibility("u2", "SUSI")
        self.assertFalse(ok)
        self.assertTrue(any((not flag) and "VAPH" in txt for flag, txt in checks))

        ep.sell_stock("u2", "Bob", "VAPH", 2)
        ok2, _, _ = job_ui.check_application_eligibility("u2", "SUSI")
        self.assertTrue(ok2)

        ok_s, _ = job_ui.submit_job_application("u2", "Bob", "SUSI", 7, 100)
        self.assertTrue(ok_s)
        self.assertEqual(ep.get_multi_wallet("u2")["vanngockhoa"], 0)  # 10 - 10 fee

    def test_ecos_neutral_no_rival_check(self):
        ep.add_currency("u3", "Carol", "nganphieu", 10000)
        ep.add_currency("u3", "Carol", "vanngockhoa", 5)
        ep.buy_stock("u3", "Carol", "VAPH", 1)
        ep.buy_stock("u3", "Carol", "SUSI", 1)
        ok, checks, _ = job_ui.check_application_eligibility("u3", "ECOS")
        self.assertTrue(ok)
        self.assertEqual(len(checks), 3)  # no 2 rival checks

        ok_s, _ = job_ui.submit_job_application("u3", "Carol", "ECOS", 7, 80)
        self.assertTrue(ok_s)
        self.assertEqual(ep.get_multi_wallet("u3")["vanngockhoa"], 0)  # 5 - 5 fee

    def test_medx_and_wood_fees_and_work_cooldowns(self):
        ep.add_currency("u4", "Dave", "vanngockhoa", 30)
        ok_m, _ = job_ui.submit_job_application("u4", "Dave", "MEDX", 14, 450)
        self.assertTrue(ok_m)
        self.assertEqual(ep.get_multi_wallet("u4")["vanngockhoa"], 5)  # 30 - 25 fee

        ok_w1, _ = ep.do_work_shift("u4", "Dave")
        self.assertTrue(ok_w1)
        ok_w2, msg_w2 = ep.do_work_shift("u4", "Dave")
        self.assertFalse(ok_w2)
        self.assertTrue("59s" in msg_w2 or "60s" in msg_w2 or "1p" in msg_w2, msg_w2)

        ep.add_currency("u5", "Eve", "vanngockhoa", 30)
        ok_wd, _ = job_ui.submit_job_application("u5", "Eve", "WOOD", 14, 500)
        self.assertTrue(ok_wd)
        self.assertEqual(ep.get_multi_wallet("u5")["vanngockhoa"], 0)  # 30 - 30 fee
        ok_wd1, _ = ep.do_work_shift("u5", "Eve")
        self.assertTrue(ok_wd1)
        ok_wd2, msg_wd2 = ep.do_work_shift("u5", "Eve")
        self.assertFalse(ok_wd2)
        self.assertTrue("59s" in msg_wd2 or "60s" in msg_wd2 or "1p" in msg_wd2, msg_wd2)

    def test_submit_and_early_resign_penalty(self):
        ep.add_currency("u1", "Alice", "vanngockhoa", 350)
        ok, msg = job_ui.submit_job_application("u1", "Alice", "VAPH", 10, 300)
        self.assertTrue(ok)
        self.assertIn("Vạn Phát", msg)
        self.assertEqual(ep.get_multi_wallet("u1")["vanngockhoa"], 335)  # 350 - 15 fee
        self.assertEqual(job_ui.get_company_headcount("VAPH"), 1)

        ok_r, msg_r = job_ui.resign_job("u1", "Alice")
        self.assertTrue(ok_r)
        self.assertIn("300", msg_r)
        self.assertEqual(ep.get_multi_wallet("u1")["vanngockhoa"], 35)  # 335 - 300 penalty

        # Cannot immediately reapply within 3 days
        ok_re, _, _ = job_ui.check_application_eligibility("u1", "VAPH")
        self.assertFalse(ok_re)


    def test_v12_all_seven_job_cmds_and_60s_cd(self):
        expected = {
            "VAPH": "sjobdaomo", "SUSI": "sjobsushi", "NEXT": "sjobnext",
            "ECOS": "sjobecos", "LOGX": "sjoblogx", "MEDX": "sjobmedx", "WOOD": "sjobwood",
        }
        for code, cmd in expected.items():
            info = job_ui.CORPORATIONS[code]
            self.assertEqual(info["job_cmd"], cmd)
            self.assertEqual(info["work_cd_sec"], 60)
            self.assertNotIn("_", cmd)
            self.assertEqual(len(job_ui.COMPANY_JOB_LOOT[code]), 5)

    def test_v12_mismatch_probation_withdraw_and_atomic_resign(self):
        ep.add_currency("u50", "An", "vanngockhoa", 350)
        ok, _ = job_ui.submit_job_application("u50", "An", "VAPH", 10, 300)
        self.assertTrue(ok)
        ok_bad, msg_bad = job_ui.do_company_job("u50", "An", "sjobsushi")
        self.assertFalse(ok_bad)
        self.assertIn("sjobdaomo", msg_bad)
        ok_w, msg_w = job_ui.do_company_job("u50", "An", "sjobdaomo")
        self.assertTrue(ok_w)
        self.assertIn("thử việc", msg_w.lower())

        # Seed unpaid salary + shifts, test negative guard & atomic resign
        with db_core._connect() as conn:
            conn.execute("UPDATE user_jobs SET unpaid_salary_orbs=25.8, shifts=5 WHERE discord_id='u50'")
            conn.commit()
        ok_r, msg_r = job_ui.resign_job("u50", "An")
        self.assertTrue(ok_r)
        self.assertIn("+25", msg_r)
        self.assertIn("-300", msg_r)
        # 350 - 15 + 25 - 300 = 60
        self.assertEqual(ep.get_multi_wallet("u50")["vanngockhoa"], 60)
        with db_core._connect() as conn:
            r = conn.execute("SELECT shifts, unpaid_salary_orbs, company FROM user_jobs WHERE discord_id='u50'").fetchone()
        self.assertEqual(r["company"], "")
        self.assertEqual(int(r["shifts"]), 0)
        self.assertEqual(float(r["unpaid_salary_orbs"]), 0.0)

if __name__ == "__main__":
    unittest.main()
