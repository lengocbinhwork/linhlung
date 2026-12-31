"""Kiểm thử SQLite FTS5 (Schema v13): migration idempotent, backup trước migrate và tìm kiếm tiếng Việt."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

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
        # Từ V8 có 8 nguồn thư mục; total phải bằng tổng TẤT CẢ nguồn (kể cả 6 mục mới,
        # kể cả khi thư mục mới đang có dữ liệu).
        for key in ("thanh_tuu", "tham_hiem", "cot_truyen", "dau_chan", "phong_vat", "nghe_nghiep"):
            self.assertIn(key, counts)
        self.assertEqual(counts["total"], sum(v for k, v in counts.items() if k != "total"))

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

    def test_snapshot_khu_trung_theo_source_key(self):
        """Snapshot tích lũy có dòng lặp: chỉ giữ bản ghi đầu tiên cho mỗi source_key."""
        import json

        snap = Path(self._tmp.name) / "snapshot_dup.json"
        snap.write_text(
            json.dumps(
                [
                    {"category": "meo_game", "subject": "Trùng Khóa", "fact": "bản đầu tiên"},
                    {"category": "meo_game", "subject": "Trùng Khóa", "fact": "bản lặp bị bỏ"},
                    {"category": "meo_game", "subject": "  trùng khóa  ", "fact": "chỉ khác khoảng trắng/hoa thường"},
                    {"category": "ky_ngo", "subject": "Khác", "fact": "khác khóa"},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        entries = fts_search._load_snapshot_entries(str(snap))
        keys = [e[1] for e in entries]
        self.assertEqual(len(entries), 2)
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(keys[0], "meo_game:trùng khóa")
        first = next(e for e in entries if e[1] == "meo_game:trùng khóa")
        self.assertEqual(first[4], "bản đầu tiên")

    def test_index_snapshot_that_khong_co_source_key_trung(self):
        counts = fts_search.index_json_knowledge_sources()
        self.assertGreater(counts["total"], 500)  # số mục thật tăng khi bot học thêm
        with db_core._connect() as conn:
            dup = conn.execute(
                "SELECT source_type, source_key, COUNT(*) c FROM knowledge_fts "
                "GROUP BY source_type, source_key HAVING c > 1"
            ).fetchall()
            self.assertEqual(dup, [], f"còn bản ghi trùng: {dup[:3]}")

    def test_ddl_chi_index_title_ascii_va_content_ascii(self):
        """title/content gốc để UNINDEXED; title_ascii/content_ascii vẫn được lập chỉ mục."""
        with db_core._connect() as conn:
            ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'knowledge_fts'").fetchone()[0]
        self.assertIn("title UNINDEXED", ddl)
        self.assertIn("content UNINDEXED", ddl)
        self.assertNotIn("title_ascii UNINDEXED", ddl)
        self.assertNotIn("content_ascii UNINDEXED", ddl)
        self.assertIn("category", ddl)

    def test_nang_cap_bang_fts5_cu_giu_nguyen_ban_ghi(self):
        """Bảng FTS5 shape cũ (title/content được index) được nâng cấp tại chỗ, không mất dữ liệu."""
        old_db = os.path.join(self._tmp.name, "old_shape.db")
        conn = sqlite3.connect(old_db)
        try:
            conn.execute(
                "CREATE VIRTUAL TABLE knowledge_fts USING fts5("
                "source_type UNINDEXED, source_key UNINDEXED, category, title, content, "
                "title_ascii, content_ascii, tokenize='unicode61 remove_diacritics 2')"
            )
            conn.execute(
                "INSERT INTO knowledge_fts VALUES "
                "('knowledge','meo_game:cũ','meo_game','Cũ','nội dung cũ','cu','noi dung cu')"
            )
            conn.commit()

            self.assertTrue(fts_search.ensure_fts5_table(conn))
            ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'knowledge_fts'").fetchone()[0]
            self.assertIn("title UNINDEXED", ddl)
            self.assertIn("content UNINDEXED", ddl)
            rows = conn.execute(
                "SELECT source_key, category, title, content, title_ascii, content_ascii FROM knowledge_fts"
            ).fetchall()
            self.assertEqual(
                rows,
                [("meo_game:cũ", "meo_game", "Cũ", "nội dung cũ", "cu", "noi dung cu")],
            )
            # Chạy lại vẫn idempotent, không nhân đôi bản ghi.
            self.assertTrue(fts_search.ensure_fts5_table(conn))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM knowledge_fts").fetchone()[0], 1)
        finally:
            conn.close()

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
