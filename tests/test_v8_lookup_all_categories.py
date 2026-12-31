"""Hồi quy V8: 8 mục tra cứu đều có thư mục JSON, lưới bản đồ và chỉ mục FTS5.

Bao phủ:
- LookupCategory của cả 8 mục có ``folder`` / ``fts_source`` / ``context``.
- ``index_json_knowledge_sources`` + ``fts_index_stats`` đánh chỉ mục đủ 8 nguồn.
- JSON mẫu trong thư mục tạm (cot_truyen, thanh_tuu) tra được cả có dấu/không dấu.
- Thư mục rỗng -> menu fallback ``_reply_topic`` thay vì trang lỗi trống.
"""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import core.lookup_hub_panel as lookuphub
import core.lookup_service as lookup_service
import services.db_core as db_core
import services.fts_search as fts_search
from shared import config as shared_config

ALL_KEYS = (
    "ky_ngo",
    "nhan_gian",
    "thanh_tuu",
    "tham_hiem",
    "cot_truyen",
    "dau_chan",
    "phong_vat",
    "nghe_nghiep",
)


def _write_map(folder: str, filename: str, map_name: str, quest_name: str, aliases: list[str]) -> None:
    payload = {
        "map": map_name,
        "aliases": aliases,
        "quests": [
            {
                "name": quest_name,
                "tier": "Chính tuyến",
                "area": "Khu thử nghiệm",
                "coords": "(905, 593)",
                "condition": "Điều kiện thử nghiệm",
            }
        ],
    }
    Path(folder, filename).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


class TestLookupCategoriesAll(unittest.TestCase):
    def test_ca_tam_muc_co_folder_fts_va_context(self):
        for key in ALL_KEYS:
            category = lookup_service.get_category(key)
            self.assertIsNotNone(category, key)
            self.assertEqual(category.folder, key)
            self.assertEqual(category.fts_source, (key,))
            self.assertEqual(category.context, key)
            self.assertTrue(shared_config.LOOKUP_DATA_DIRS[key].endswith(os.path.join("data", key)))

    def test_sau_muc_moi_giu_topic_du_phong(self):
        for key in ("thanh_tuu", "tham_hiem", "cot_truyen", "dau_chan", "phong_vat", "nghe_nghiep"):
            self.assertTrue(lookup_service.get_category(key).topic)

    def test_map_categories_du_tam_muc(self):
        self.assertEqual({c.key for c in lookup_service.map_categories()}, set(ALL_KEYS))


class TestLookupFtsAllSources(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "lookup_all.db")
        self._p = patch.object(db_core, "DB_PATH", self.db_path)
        self._p.start()
        db_core.close_all_connections()
        db_core.init_db()
        self.dirs: dict[str, str] = {}
        for key in ALL_KEYS:
            folder = os.path.join(self._tmp.name, key)
            os.makedirs(folder, exist_ok=True)
            self.dirs[key] = folder
        _write_map(
            self.dirs["cot_truyen"], "hoa_cot_mi.json", "Hóa Cốt Mị", "Hóa Cốt Mị", ["hoa cot mi", "hcm"]
        )
        _write_map(
            self.dirs["thanh_tuu"], "thanh_tuu_bien_kinh.json", "Biện Kinh", "Thành Tựu Biện Kinh", ["bien kinh"]
        )

    def tearDown(self):
        db_core.close_all_connections()
        self._p.stop()
        self._tmp.cleanup()

    def _index(self) -> dict[str, int]:
        kwargs = {f"{key}_dir": self.dirs[key] for key in ALL_KEYS}
        kwargs["snapshot_path"] = os.path.join(self._tmp.name, "snapshot_empty.json")
        Path(kwargs["snapshot_path"]).write_text("[]", encoding="utf-8")
        return fts_search.index_json_knowledge_sources(**kwargs)

    def test_index_va_stats_du_tam_nguon(self):
        counts = self._index()
        self.assertEqual(counts["cot_truyen"], 1)
        self.assertEqual(counts["thanh_tuu"], 1)
        for key in ALL_KEYS:
            self.assertIn(key, counts)
        self.assertEqual(counts["total"], 2)

        stats = fts_search.fts_index_stats()
        self.assertEqual(stats["cot_truyen"], 1)
        self.assertEqual(stats["thanh_tuu"], 1)
        for key in ALL_KEYS:
            self.assertIn(key, stats)
        self.assertIn("knowledge", stats)
        self.assertEqual(stats["total"], 2)

    def test_tim_cot_truyen_co_dau_va_khong_dau(self):
        self._index()
        accented = fts_search.search_fts("Hóa Cốt Mị", source_types=("cot_truyen",))
        ascii_hits = fts_search.search_fts("hoa cot mi", source_types=("cot_truyen",))
        self.assertGreater(len(accented), 0)
        self.assertGreater(len(ascii_hits), 0)
        self.assertEqual(accented[0]["source_key"], ascii_hits[0]["source_key"])
        self.assertIn("Hóa Cốt Mị", accented[0]["title"])

    def test_tim_thanh_tuu_theo_alias(self):
        self._index()
        hits = fts_search.search_fts("bien kinh", source_types=("thanh_tuu",))
        self.assertGreater(len(hits), 0)
        self.assertIn("Thành Tựu Biện Kinh", hits[0]["title"])

    def test_load_lookup_json_dir_doc_dung_schema(self):
        items = shared_config.load_lookup_json_dir(self.dirs["cot_truyen"])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["map"], "Hóa Cốt Mị")
        self.assertEqual(items[0]["quests"][0]["name"], "Hóa Cốt Mị")


class TestLookupGridFallback(unittest.TestCase):
    def test_thu_muc_rong_fallback_topic(self):
        interaction = object()
        spec = next(s for s in lookuphub.GAME_OPTIONS if s.key == "thanh_tuu")
        with patch.object(lookuphub, "list_map_names", return_value=[]), patch.object(
            lookuphub, "_reply_topic", new=AsyncMock()
        ) as reply_topic, patch.object(lookuphub, "_show_map_grid", new=AsyncMock()) as show_grid:
            import asyncio

            asyncio.run(lookuphub.LookupHubView("main").handle_action(interaction, spec))
        reply_topic.assert_awaited_once_with(interaction, "thanh_tuu")
        show_grid.assert_not_awaited()

    def test_thu_muc_co_du_lieu_mo_luoi(self):
        interaction = object()
        spec = next(s for s in lookuphub.GAME_OPTIONS if s.key == "cot_truyen")
        with patch.object(lookuphub, "list_map_names", return_value=["Hóa Cốt Mị"]), patch.object(
            lookuphub, "_reply_topic", new=AsyncMock()
        ) as reply_topic, patch.object(lookuphub, "_show_map_grid", new=AsyncMock()) as show_grid:
            import asyncio

            asyncio.run(lookuphub.LookupHubView("main").handle_action(interaction, spec))
        show_grid.assert_awaited_once()
        self.assertEqual(show_grid.await_args.args[1], "cot_truyen")
        self.assertEqual(show_grid.await_args.kwargs.get("names"), ["Hóa Cốt Mị"])
        reply_topic.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
