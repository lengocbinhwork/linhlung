"""Unit tests verifying Sprint 2 (pending_bets, zero circular imports, module split) and Sprint 3 (zero print(), WAL maint)."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import ast
from collections import defaultdict
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

import services.db_core as db_core


class TestSprint2AndSprint3(unittest.TestCase):
    def test_pending_bets_record_clear_and_refund_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            test_db = os.path.join(tmp, "pending.db")
            with patch.object(db_core, "DB_PATH", test_db):
                db_core.init_db()
                # Round 1 settled -> cleared
                db_core.record_pending_bet("r_ok", "taixiu", "u1", 250, "Alice")
                cleared = db_core.clear_pending_round("r_ok")
                self.assertEqual(cleared, 1)

                # Round 2 crashed -> stale pending bet refunded automatically
                db_core.record_pending_bet("r_crash", "taixiu", "u2", 500, "Bob")
                conn = sqlite3.connect(test_db)
                try:
                    conn.execute("UPDATE pending_bets SET created_ts = ?", (time.time() - 300.0,))
                    conn.commit()
                finally:
                    conn.close()

                refunded = db_core.refund_stale_pending_bets(max_age_sec=60.0)
                self.assertEqual(len(refunded), 1)
                self.assertEqual(refunded[0]["discord_id"], "u2")
                self.assertEqual(refunded[0]["amount"], 500)

                conn = sqlite3.connect(test_db)
                try:
                    bal = conn.execute("SELECT balance FROM economy_wallets WHERE discord_id = 'u2'").fetchone()[0]
                    left = conn.execute("SELECT COUNT(*) FROM pending_bets").fetchone()[0]
                    tx = conn.execute("SELECT tx_type, amount FROM game_transactions WHERE discord_id = 'u2'").fetchone()
                    self.assertEqual(bal, 500)
                    self.assertEqual(left, 0)
                    self.assertEqual(tx, ("refund", 500))
                finally:
                    conn.close()

    def test_zero_circular_imports_including_lazy(self):
        prod_py = sorted(Path(".").glob("*.py"))
        mod_names = {p.stem for p in prod_py}
        edges = defaultdict(set)

        for p in prod_py:
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        m = a.name.split(".")[0]
                        if m in mod_names and m != p.stem:
                            edges[p.stem].add(m)
                elif isinstance(node, ast.ImportFrom):
                    m = (node.module or "").split(".")[0]
                    if m in mod_names and m != p.stem:
                        edges[p.stem].add(m)

        cycles = []

        def dfs(start, cur, path):
            for nxt in edges[cur]:
                if nxt == start and len(path) >= 2:
                    cycles.append(tuple(path + [nxt]))
                elif nxt not in path and nxt > start and len(path) < 5:
                    dfs(start, nxt, path + [nxt])

        for m in sorted(mod_names):
            dfs(m, m, [m])

        self.assertEqual(cycles, [], f"Circular imports still exist: {cycles}")

    def test_zero_raw_print_calls_in_prod(self):
        hits = []
        for p in sorted(Path(".").glob("*.py")):
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "print"
                ):
                    hits.append(f"{p.name}:{node.lineno}")
        self.assertEqual(hits, [], f"Raw print() calls remain in prod: {hits}")

    def test_split_modules_exist_and_requirements_pinned(self):
        for fname in ("economy/economy_router.py", "community/community_activity.py", "economy/community_bank.py"):
            self.assertTrue(Path(fname).is_file(), f"Missing split module {fname}")
        req = Path("requirements.txt").read_text(encoding="utf-8")
        for line in [x.strip() for x in req.splitlines() if x.strip() and not x.startswith("#")]:
            self.assertIn("<", line, f"Dependency missing upper-bound pin: {line}")


if __name__ == "__main__":
    unittest.main()
