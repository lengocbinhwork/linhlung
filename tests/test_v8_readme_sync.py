"""Hồi quy B4-16: README phải khớp code hiện hành (schema, chỉ mục, panel, lệnh, lockfile)."""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import core.config as config
import services.db_core as db_core

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


class TestReadmeMatchesCode(unittest.TestCase):
    def test_schema_version_khop_db_core(self):
        m_readme = re.search(r"Schema\s+v(\d+)", README)
        m_db = re.search(r"_SCHEMA_VERSION\s*=\s*(\d+)", (ROOT / "services/db_core.py").read_text(encoding="utf-8"))
        self.assertIsNotNone(m_readme)
        self.assertIsNotNone(m_db)
        self.assertEqual(m_readme.group(1), m_db.group(1))

    def test_so_chi_muc_trong_readme_khop_sqlite(self):
        m = re.search(r"(\d+)\s+chỉ mục", README)
        self.assertIsNotNone(m, "README không nêu số chỉ mục")
        doc_count = int(m.group(1))
        with tempfile.TemporaryDirectory() as d:
            db_path = os.path.join(d, "readme.db")
            with patch.object(config, "DB_PATH", db_path), patch.object(db_core, "DB_PATH", db_path):
                db_core.init_db()
                with db_core._connect() as conn:
                    actual = conn.execute(
                        "SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"
                    ).fetchone()[0]
        self.assertEqual(doc_count, int(actual), "README lệch số chỉ mục so với schema thật")

    def test_so_bang_trong_readme_khop_ddl(self):
        m = re.search(r"(\d+)\s+bảng", README)
        self.assertIsNotNone(m)
        schema_src = (ROOT / "services/db_schema.py").read_text(encoding="utf-8")
        created = len(re.findall(r"CREATE TABLE(?: IF NOT EXISTS)?\s+[A-Za-z_]", schema_src))
        self.assertEqual(int(m.group(1)), created)

    def test_mo_ta_panel_khop_so_menu_select(self):
        from core.game_hub_panel import GameHubView

        items = [type(i).__name__ for i in GameHubView().children]
        selects = [n for n in items if n.endswith("Select")]
        self.assertEqual(len(selects), 4)
        self.assertIn("4 menu chọn", README)
        self.assertNotIn("12 nút", README, "README còn mô tả bảng 12 nút đã bị thay bằng 4 Select")

    def test_lenh_quan_trong_deu_co_trong_readme(self):
        for cmd in (
            "sadmintien", "sadminquall", "scongxu", "struxu", "sadminxu", "ssetupadmin",
            "swork", "smotk", "sgui", "srut", "svay", "strano", "sanxin", "sjob",
        ):
            self.assertIn(f"`{cmd}", README, f"README thiếu lệnh {cmd}")

    def test_lockfile_va_ci_duoc_mo_ta(self):
        self.assertIn("2.7.1", README)
        self.assertIn("--require-hashes", README)


if __name__ == "__main__":
    unittest.main()
