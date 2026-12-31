"""Hồi quy cho đợt rà soát V6.1 (Pha 2) — mỗi lớp lỗi có ít nhất một test khoá hành vi.

Bao phủ:
- P0: requirements.lock/.env.example đủ để tái lập môi trường; giá cổ phiếu chỉ còn
  MỘT nguồn; tệp cờ ``bot_running.lock`` có nhịp tim (chống phục hồi DB nóng).
- P1: múi giờ dự phòng khi thiếu tzdata; ngân sách thinking không vượt max_output_tokens;
  FTS5 đồng bộ khi sửa/xoá tri thức và không gộp mất fact; truy hồi tri thức không dấu;
  sổ cái 2 chiều khi chuyển tiền; chặn hạ cấp schema; vòng bảo trì WAL không quay vòng.
- P2: state runtime không lọt watch-list Drive, gói zip sạch, thư mục bind-mount có .gitkeep,
  allowlist bảng đủ, phục hồi DB xoá WAL trước khi thay tệp.
"""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import asyncio
import glob
import json
import os
import re
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import core.config as config
import core.memory_engine as memory_engine
import services.db_core as db_core
import services.fts_search as fts_search
from shared import bot_lock

ROOT = Path(__file__).resolve().parents[1]


class _TempDB(unittest.TestCase):
    """DB SQLite tạm cho mỗi test (không đụng data/ của dự án)."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_v61.db")
        self.backup_dir = os.path.join(self.tmpdir.name, "backups")
        self._patches = [
            patch.object(config, "DB_PATH", self.db_path),
            patch.object(config, "BACKUP_DIR", self.backup_dir),
            patch.object(db_core, "DB_PATH", self.db_path),
            patch.object(db_core, "BACKUP_DIR", self.backup_dir),
        ]
        for p in self._patches:
            p.start()
        db_core.init_db()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self.tmpdir.cleanup()


class TestEnvironmentReproducibility(unittest.TestCase):
    """P0: thiếu requirements.lock làm `docker build` hỏng và CI bỏ qua kiểm hash."""

    def test_lockfile_ton_tai_va_co_hash(self):
        lock = ROOT / "requirements.lock"
        self.assertTrue(lock.is_file())
        text = lock.read_text(encoding="utf-8")
        self.assertIn("--hash=sha256:", text)
        self.assertGreater(text.count("--hash=sha256:"), 40)

    def test_env_example_phu_moi_bien_cua_config_that(self):
        env_src = (ROOT / ".env.example").read_text(encoding="utf-8")
        ex_keys = set(re.findall(r"^([A-Z0-9_]+)=", env_src, re.MULTILINE))
        pat = re.compile(r"(?:os\.getenv|os\.environ\.get|_env_int|_env_float)\(\s*['\"]([A-Z0-9_]+)['\"]")
        for rel in ("shared/config.py", "dashboard/app.py", "shared/logger_setup.py", "shared/bot_lock.py"):
            keys = set(pat.findall((ROOT / rel).read_text(encoding="utf-8")))
            self.assertEqual(sorted(keys - ex_keys), [], f"{rel} thiếu biến trong .env.example")

    def test_requirements_co_tzdata(self):
        req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("tzdata", req)

    def test_tzdata_nam_trong_lock(self):
        lock = (ROOT / "requirements.lock").read_text(encoding="utf-8")
        self.assertRegex(lock, r"(?m)^tzdata==")


class TestTimezoneFallback(unittest.TestCase):
    """P1: ZoneInfo không có dữ liệu IANA (slim image/Termux/Windows) không được làm sập bot."""

    def test_van_tra_ve_utc7_khi_thieu_du_lieu_iana(self):
        import services.utils as utils

        with patch.object(utils, "ZoneInfo", side_effect=utils.ZoneInfoNotFoundError("Asia/Ho_Chi_Minh")):
            tz = utils._vn_tz()
        self.assertIsNotNone(tz.utcoffset(None))
        self.assertEqual(tz.utcoffset(None).total_seconds(), 7 * 3600)

    def test_vn_now_khong_nem(self):
        import services.utils as utils

        self.assertIsNotNone(utils.vn_now().tzinfo)


class TestBotLockHeartbeat(unittest.TestCase):
    """P0: cờ bot hết hạn sau 1 giờ -> dashboard cho phép ghi đè DB đang mở."""

    def test_heartbeat_lam_moi_mtime(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bot_running.lock")
            env = {"BOT_LOCK_HEARTBEAT_SEC": "0.05"}
            with patch.dict(os.environ, env, clear=False):
                bot_lock.acquire(path)
                try:
                    os.utime(path, (time.time() - 7200, time.time() - 7200))
                    before = os.stat(path).st_mtime
                    deadline = time.time() + 2.0
                    while time.time() < deadline and os.stat(path).st_mtime <= before + 0.1:
                        time.sleep(0.05)
                    self.assertGreater(os.stat(path).st_mtime, before + 0.1)
                finally:
                    bot_lock.release(path)
            self.assertFalse(os.path.exists(path))


class TestThinkingBudget(_TempDB):
    """P1: thinking_budget > max_output_tokens làm phản hồi rỗng và đốt dãy fallback."""

    def test_max_tokens_lon_hon_budget(self):
        from core.thinking_engine import build_generation_params

        cfg = {
            "temperature": 0.68,
            "guide_temperature": 0.55,
            "thinking_budget": 0,
            "guide_thinking_budget": 1024,
            "independent_thinking": True,
        }
        params = build_generation_params(cfg, True, "archive", "", "hỏi bình thường")
        self.assertGreater(params["max_output_tokens"], params["thinking_budget"])
        self.assertGreaterEqual(params["max_output_tokens"] - params["thinking_budget"], 256)


class TestKnowledgeFtsSync(_TempDB):
    """P2: FTS5 không tự đồng bộ theo bảng gốc -> sửa/xoá phải dựng lại chỉ mục."""

    def test_sua_tri_thuc_cap_nhat_fts(self):
        fact_cu = "Kỳ Ngộ Băng Quỳnh mở lúc 8 giờ tối"
        memory_engine.upsert_knowledge_item("meo_game", "Kỳ Ngộ", fact_cu)
        fact_moi = fact_cu + " (đã đổi sang 21 giờ)"
        memory_engine.upsert_knowledge_item("meo_game", "Kỳ Ngộ", fact_moi)
        row = next(r for r in memory_engine.list_knowledge(limit=20) if "Băng Quỳnh" in str(r["fact"]))
        self.assertEqual(str(row["fact"]), fact_moi)
        hits = fts_search.search_fts("Băng Quỳnh")
        self.assertTrue(hits)
        # FTS phải phản ánh đúng nội dung trong bảng gốc, không giữ bản cũ.
        self.assertIn(fact_moi, [h["content"] for h in hits])

    def test_xoa_tri_thuc_xoa_khoi_fts(self):
        import core.memory_gossip_service as gossip

        memory_engine.upsert_knowledge_item("meo_game", "Phụ Bản", "Phụ bản Côn Lôn Hư mở lúc 20:00")
        rows = memory_engine.list_knowledge(limit=10)
        self.assertTrue(rows)
        target = next(r for r in rows if "Côn Lôn Hư" in str(r.get("fact", "")))
        self.assertTrue(gossip.delete_knowledge_by_id(target["id"]))
        self.assertFalse(any("Côn Lôn Hư" in h["content"] for h in fts_search.search_fts("Côn Lôn Hư")))

    def test_fact_khong_chu_de_khong_bi_gop(self):
        memory_engine.upsert_knowledge_item("thong_bao", "", "Sự kiện Tết diễn ra ở Trà Quán")
        memory_engine.upsert_knowledge_item("thong_bao", "", "Bảo trì máy chủ lúc 3 giờ sáng")
        stats = fts_search.fts_index_stats()
        self.assertEqual(stats["knowledge"], 2)
        self.assertTrue(fts_search.search_fts("Tết"))
        self.assertTrue(fts_search.search_fts("Bảo trì"))


class TestAccentInsensitiveRetrieval(_TempDB):
    """P1: người dùng gõ không dấu vẫn phải truy hồi được tri thức có dấu."""

    def test_truy_hoi_khong_dau(self):
        memory_engine.upsert_knowledge_item(
            "meo_game", "Băng Quỳnh", "Băng Quỳnh có 60 điểm thu thập tại Côn Lôn Hư"
        )
        accented = memory_engine.format_relevant_knowledge("băng quỳnh ở đâu", set(), 3)
        unaccented = memory_engine.format_relevant_knowledge("bang quynh o dau", set(), 3)
        self.assertIn("Băng Quỳnh", accented)
        self.assertIn("Băng Quỳnh", unaccented)

    def test_khong_khop_substring_sai_tu(self):
        memory_engine.upsert_knowledge_item("meo_game", "Săn thú", "Săn thú rừng xanh cần cung tên")
        # "ăn" không được khớp vào "săn" khi truy vấn chỉ có "ăn".
        self.assertEqual(memory_engine.format_relevant_knowledge("ăn", {"gì"}, 3), "")


class TestLedgerSymmetry(_TempDB):
    """P1: chuyển tiền P2P phải ghi sổ cái cả chiều gửi và chiều nhận."""

    def test_chuyen_tien_ghi_hai_dong_ledger(self):
        import economy.economy_plus as ep

        ep.add_currency("u1", "Alice", "nganphieu", 5000)
        ok, _ = ep.transfer_currency("u1", "Alice", "u2", "Bob", "nganphieu", 1200)
        self.assertTrue(ok)
        with db_core._connect() as conn:
            rows = conn.execute(
                "SELECT discord_id, tx_type, amount FROM game_transactions "
                "WHERE tx_type IN ('transfer_out','transfer_in') ORDER BY id"
            ).fetchall()
        pairs = [(str(r["discord_id"]), str(r["tx_type"]), int(r["amount"])) for r in rows]
        self.assertEqual(pairs, [("u1", "transfer_out", -1200), ("u2", "transfer_in", 1200)])

    def test_xu_cong_vao_cot_vi_tieu_duoc(self):
        import economy.economy_plus as ep

        ep.add_currency("u3", "Carol", "xu", 1)
        ok, remaining = ep.atomic_spend_currency("u3", "Carol", "xu", 1)
        self.assertTrue(ok)
        self.assertEqual(remaining, 0)


class TestStockSingleSource(_TempDB):
    """P0: giá cổ phiếu chỉ còn một nguồn (stock_ui.STOCK_CATALOG)."""

    def test_sdanhmuc_khong_ghi_gia_legacy(self):
        import economy.economy_plus as ep
        from economy.stock_ui import STOCK_CATALOG

        ep.get_portfolio_text("u9", "Tester")  # đường đọc từng ghi giá legacy
        with db_core._connect() as conn:
            rows = conn.execute(
                "SELECT symbol, price FROM stock_market WHERE symbol IN ('NEXT','WOOD','VAPH')"
            ).fetchall()
        prices = {str(r["symbol"]): int(r["price"]) for r in rows}
        self.assertEqual(prices["NEXT"], STOCK_CATALOG["NEXT"]["base_price"])
        self.assertEqual(prices["WOOD"], STOCK_CATALOG["WOOD"]["base_price"])
        self.assertEqual(prices["VAPH"], STOCK_CATALOG["VAPH"]["base_price"])


class TestSchemaGuards(_TempDB):
    """P2: không hạ cấp user_version; allowlist bảng phải đủ."""

    def test_tu_choi_ha_cap_schema(self):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("PRAGMA user_version = 99;")
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(RuntimeError):
            db_core.init_db()

    def test_allowlist_phu_du_bang_ddl(self):
        schema_src = (ROOT / "services/db_schema.py").read_text(encoding="utf-8")
        created = set(re.findall(r"CREATE TABLE(?: IF NOT EXISTS)?\s+([A-Za-z_][A-Za-z0-9_]*)", schema_src))
        missing = sorted(created - set(db_core._ALLOWED_SCHEMA_TABLES))
        self.assertEqual(missing, [])


class TestBackupDurability(_TempDB):
    """P2: backup phải fsync + kiểm integrity trước khi báo thành công."""

    def test_backup_hop_le_qua_integrity(self):
        dest = os.path.join(self.backup_dir, "snapshot.db")
        self.assertTrue(db_core.create_db_backup(dest))
        self.assertTrue(db_core.verify_db_integrity(dest))
        self.assertFalse(os.path.exists(dest + ".tmp"))

    def test_verify_integrity_tu_choi_tep_hong(self):
        bad = os.path.join(self.tmpdir.name, "corrupt.db")
        Path(bad).write_bytes(b"SQLite format 3\x00" + b"\x00" * 512)
        self.assertFalse(db_core.verify_db_integrity(bad))


class TestPackagingHygiene(unittest.TestCase):
    """P2: state runtime + log/DB không được lọt vào gói bàn giao."""

    def test_state_runtime_khong_lot_watch_list(self):
        self.assertFalse([f for f in config.DATA_SYNC_FILES if f.endswith("_state.json")])

    def test_script_zip_loai_tru_bi_mat_va_state(self):
        src = (ROOT / "scripts/backup_source_zip.py").read_text(encoding="utf-8")
        for name in (".env", "token.json", "gdrive_credentials_3.json", ".code_sync_state.json"):
            self.assertIn(name, src)
        self.assertIn('_state.json', src)

    def test_thu_muc_bind_mount_co_gitkeep(self):
        for name in ("backups", "chat_logs"):
            self.assertTrue((ROOT / name / ".gitkeep").is_file(), f"thiếu {name}/.gitkeep")

    def test_script_dong_goi_bo_qua_db_va_log(self):
        """DB/log runtime có thể được test tạo ra; bắt buộc script đóng gói phải loại bỏ."""
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "backup_source_zip", ROOT / "scripts/backup_source_zip.py"
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        for rel in ("data/linhlung_memory.db", "data/linhlung_memory.db-wal", "chat_logs/linhlung_bot.log"):
            self.assertTrue(mod.should_skip(rel), f"{rel} phải bị loại khỏi gói bàn giao")


class TestDashboardRestoreSafety(unittest.TestCase):
    """P2: phục hồi DB phải xoá WAL/SHM TRƯỚC khi thay tệp và verify sau khi ghi."""

    def test_thu_tu_xoa_wal_truoc_replace(self):
        src = (ROOT / "dashboard/app.py").read_text(encoding="utf-8")
        body = src[src.index("def restore_backup("):]
        body = body[: body.index("def build_overview_data")]
        self.assertLess(body.index('for suffix in ("-wal", "-shm")'), body.index("os.replace(tmp, dst)"))
        self.assertIn("_integrity_ok(dst)", body)
        self.assertIn("_fsync_path(tmp)", body)

    def test_integrity_ok_tu_choi_tep_hong(self):
        import dashboard.app as dash

        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "bad.db")
            Path(bad).write_bytes(b"not a database")
            self.assertFalse(dash._integrity_ok(bad))


class TestMaintenanceLoopNoSpin(unittest.TestCase):
    """P1: vòng bảo trì WAL không được quay vòng khi bang chiến/lễ hội đang bật."""

    def test_wait_interval_ngu_du_bat_ke_blocked(self):
        import services.schedulers as schedulers

        slept: list[float] = []

        async def _fake_sleep(sec: float) -> None:
            slept.append(sec)

        async def _run() -> None:
            with patch.object(schedulers.asyncio, "sleep", _fake_sleep), patch.object(
                schedulers, "is_auto_chat_blocked", lambda: True
            ):
                await schedulers._wait_interval(120.0, step_sec=50.0)

        asyncio.run(_run())
        self.assertAlmostEqual(sum(slept), 120.0)


class TestPanelMoneySafety(unittest.TestCase):
    """P1/P2: xác nhận cược phải ephemeral; modal admin không dùng custom_id cố định."""

    def test_confirm_cuoc_ephemeral(self):
        src = (ROOT / "community/game_panels.py").read_text(encoding="utf-8")
        self.assertIn("await interaction.response.send_message(msg, ephemeral=True)", src)
        self.assertNotIn("await interaction.response.send_message(msg)\n", src)

    def test_modal_admin_khong_custom_id_co_dinh(self):
        src = (ROOT / "core/admin_panel.py").read_text(encoding="utf-8")
        self.assertNotIn("custom_id=MODAL_CURRENCY_ID", src)
        self.assertNotIn("custom_id=MODAL_GIFT_ID", src)


if __name__ == "__main__":
    unittest.main()
