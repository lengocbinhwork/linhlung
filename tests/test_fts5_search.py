"""Kiểm thử SQLite FTS5 (Schema v13): migration idempotent, backup trước migrate và tìm kiếm tiếng Việt."""
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import core.memory_engine as memory_engine
import services.db_core as db_core
import services.fts_search as fts_search


class TestFts5Search(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "fts_test.db")
        self._p = patch.object(db_core, "DB_PATH", self.db_path)
        self._p.start()
        db_core.close_all_connections()
        db_core.init_db()

    def tearDown(self):
        db_core.close_all_connections()
        self._p.stop()
        self._tmp.cleanup()

    def test_v12_to_v13_migration_creates_backup_and_is_idempotent(self):
        # Giả lập DB thật đang ở schema v12 (chưa có bảng FTS5)
        v12_path = os.path.join(self._tmp.name, "legacy_v12.db")
        with patch.object(db_core, "DB_PATH", v12_path):
            db_core.close_all_connections()
            db_core.init_db()
            with db_core._connect() as c:
                c.execute("DROP TABLE IF EXISTS knowledge_fts;")
                c.execute("PRAGMA user_version = 12;")
            db_core.close_all_connections()

        tmp_bdir = os.path.join(self._tmp.name, "backups")
        with patch.object(db_core, "DB_PATH", v12_path), patch.object(db_core, "BACKUP_DIR", tmp_bdir):
            db_core.close_all_connections()
            db_core.init_db()
            self.assertGreaterEqual(int(db_core.get_pragma_status()["user_version"]), 13)
            self.assertTrue(fts_search.is_fts5_available())
            # Chạy lại lần 2 phải idempotent
            db_core.init_db()
            self.assertGreaterEqual(int(db_core.get_pragma_status()["user_version"]), 13)

        bdir = Path(self._tmp.name) / "backups"
        self.assertTrue(bdir.is_dir())
        backups = list(bdir.glob("pre_v*_*.db"))
        self.assertGreaterEqual(len(backups), 1)

    def test_index_all_three_sources_and_search_vietnamese(self):
        counts = fts_search.index_json_knowledge_sources()
        self.assertGreater(counts["knowledge"], 0)
        self.assertGreater(counts["ky_ngo"], 0)
        self.assertGreater(counts["nhan_gian"], 0)
        self.assertEqual(counts["total"], counts["knowledge"] + counts["ky_ngo"] + counts["nhan_gian"])

        # Lập chỉ mục lặp lại không nhân đôi bản ghi
        counts2 = fts_search.index_json_knowledge_sources()
        stats = fts_search.fts_index_stats()
        self.assertEqual(stats["total"], counts2["total"])

        # Tìm kiếm có dấu và không dấu (bao gồm đ/Đ)
        hits_accented = fts_search.search_fts("Động Thiên Thừa Ảnh", source_types=("ky_ngo",))
        hits_ascii = fts_search.search_fts("dong thien thua anh", source_types=("ky_ngo",))
        self.assertGreater(len(hits_accented), 0)
        self.assertGreater(len(hits_ascii), 0)
        self.assertEqual(hits_accented[0]["source_key"], hits_ascii[0]["source_key"])

        # Tìm kiếm snapshot tiếng Việt không dấu
        snap_hits = fts_search.search_fts("con lon bang quynh", source_types=("knowledge",))
        self.assertGreater(len(snap_hits), 0)

        # Tìm kiếm nhân gian có dấu / không dấu
        ng_hits = fts_search.search_fts("lan bay trong gio", source_types=("nhan_gian",))
        self.assertGreater(len(ng_hits), 0)

    def test_safe_query_builder_handles_special_chars(self):
        for bad in ("", "   ", '"""***()^:+', "bien-kinh: (990, 755)?!"):
            res = fts_search.search_fts(bad)
            self.assertIsInstance(res, list)

    def test_upsert_knowledge_syncs_to_fts(self):
        ok = memory_engine.upsert_knowledge_item(
            category="meo_game",
            subject="Đường Môn Ẩn Sát",
            fact="Mẹo né sát thương boss ở Biện Kinh bằng kỹ năng khinh công.",
            source="test",
        )
        self.assertTrue(ok)
        hits = fts_search.search_fts("duong mon an sat", source_types=("knowledge",))
        self.assertGreater(len(hits), 0)
        self.assertIn("Đường Môn", hits[0]["title"])


if __name__ == "__main__":
    unittest.main()
