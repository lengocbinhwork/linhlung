from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import re
import sqlite3
import unittest
from pathlib import Path

import services.db_core as db_core


ROOT = Path(__file__).resolve().parent.parent


class TestV7AuditPatches2(unittest.TestCase):
    def test_all_created_tables_in_allowed_schema_tables(self) -> None:
        # DDL nằm ở services/db_schema.py (db_core.py không có CREATE TABLE), nên đọc
        # db_core.py làm test luôn rỗng. Quét cả 2 tệp để allowlist thực sự được kiểm.
        db_src = (ROOT / "services/db_schema.py").read_text(encoding="utf-8") + (
            ROOT / "services/db_core.py"
        ).read_text(encoding="utf-8")
        created = set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+([A-Za-z_][A-Za-z0-9_]*)", db_src))
        missing = sorted(created - set(db_core._ALLOWED_SCHEMA_TABLES))
        self.assertEqual(missing, [], f"Thiếu bảng trong _ALLOWED_SCHEMA_TABLES: {missing}")
        self.assertIn("job_activity_logs", db_core._ALLOWED_SCHEMA_TABLES)

    def test_column_exists_accepts_job_activity_logs(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("CREATE TABLE job_activity_logs (id INTEGER PRIMARY KEY, company TEXT)")
            self.assertTrue(db_core._column_exists(conn, "job_activity_logs", "company"))
            self.assertFalse(db_core._column_exists(conn, "job_activity_logs", "nonexistent_col"))
        finally:
            conn.close()

    def test_env_example_covers_all_config_keys(self) -> None:
        # core/config.py chỉ re-export; biến môi trường thật được đọc ở shared/config.py,
        # dashboard/app.py và shared/logger_setup.py. Trước đây test đọc core/config.py nên
        # luôn rỗng -> "xanh giả" dù .env.example thiếu hoàn toàn.
        sources = ("shared/config.py", "dashboard/app.py", "shared/logger_setup.py", "shared/bot_lock.py")
        env_src = (ROOT / ".env.example").read_text(encoding="utf-8")
        pattern = r"(?:os\.getenv|os\.environ\.get|_env_int|_env_float|_env_bool|_env_list)\(\s*['\"]([A-Z0-9_]+)['\"]"
        cfg_keys: set[str] = set()
        for rel in sources:
            cfg_keys |= set(re.findall(pattern, (ROOT / rel).read_text(encoding="utf-8")))
        self.assertGreater(len(cfg_keys), 30, "Không quét được biến môi trường của cấu hình")
        ex_keys = set(re.findall(r"^([A-Z0-9_]+)=", env_src, re.MULTILINE))
        missing = sorted(cfg_keys - ex_keys)
        self.assertEqual(missing, [], f"Thiếu biến môi trường trong .env.example: {missing}")

    def test_readme_schema_version_matches_db_core(self) -> None:
        readme_src = (ROOT / "README.md").read_text(encoding="utf-8")
        db_src = (ROOT / "services/db_core.py").read_text(encoding="utf-8")
        m_readme = re.search(r"Schema\s+v(\d+)", readme_src)
        m_db = re.search(r"_SCHEMA_VERSION\s*=\s*(\d+)", db_src)
        self.assertIsNotNone(m_readme)
        self.assertIsNotNone(m_db)
        self.assertEqual(m_readme.group(1), m_db.group(1))


if __name__ == "__main__":
    unittest.main()
