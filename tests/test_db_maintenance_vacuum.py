"""Test tự động thu hồi dung lượng SQLite: get_db_space_stats + run_auto_maintenance_vacuum.

Bảo vệ 4 nhánh hợp đồng:
- ``auto_vacuum=2`` (INCREMENTAL) + còn freelist -> ``"incremental"``.
- ``auto_vacuum=0`` (NONE) + freelist lớn -> ``"full_vacuum_to_incremental"``, VACUUM đúng 1 lần.
- Chưa đủ ngưỡng / không có freelist -> ``"noop"``.
- Mọi lỗi SQLite đều nuốt an toàn -> ``"noop"`` (không làm sập bot).
Kèm test đường dây định kỳ trong ``services/schedulers.py``.
"""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import contextlib
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import services.db_core as db_core
import services.schedulers as schedulers

_BIG_ROW = "x" * 1000
_FILLER_ROWS = 4000


class _TracingConnection:
    """Connection giả: ghi lại câu lệnh, có thể ném lỗi ở câu lệnh chỉ định."""

    def __init__(self, fail_on: str = ""):
        self.statements: list[str] = []
        self.fail_on = fail_on.upper()
        self.in_transaction = False

    def execute(self, sql, *_args, **_kwargs):
        self.statements.append(str(sql))
        if self.fail_on and str(sql).strip().upper().startswith(self.fail_on):
            raise sqlite3.OperationalError("database is locked")
        return self

    def executemany(self, sql, *_args, **_kwargs):
        self.statements.append(str(sql))
        return self

    def commit(self):
        self.statements.append("COMMIT")

    def rollback(self):
        self.statements.append("ROLLBACK")

    def fetchone(self):
        return (0,)


class _FakeBot:
    def __init__(self):
        self.ready = False
        self.closed = False

    async def wait_until_ready(self):
        self.ready = True

    def is_closed(self):
        return self.closed


class _FakeClock:
    """Đồng hồ giả: mỗi lần đọc tự nhảy thêm ``step`` giây (mô phỏng thời gian trôi)."""

    def __init__(self, now: float, step: float = 0.0):
        self._now = now
        self._step = step

    def time(self) -> float:
        current = self._now
        self._now += self._step
        return current


class _DbCase(unittest.TestCase):
    """Khởi tạo DB tạm và bơm freelist để kiểm thử thu hồi dung lượng."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "vacuum.db")
        self._p = patch.object(db_core, "DB_PATH", self.db_path)
        self._p.start()
        db_core.close_all_connections()

    def tearDown(self):
        db_core.close_all_connections()
        self._p.stop()
        self._tmp.cleanup()

    def _init_db(self) -> None:
        db_core.init_db()

    def _fill_and_free(self, rows: int = _FILLER_ROWS) -> None:
        """Tạo bảng tạm cỡ lớn rồi xoá sạch để sinh trang trống (freelist)."""
        with db_core._connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS scratch_blob (id INTEGER PRIMARY KEY, blob TEXT);")
            conn.executemany("INSERT INTO scratch_blob (blob) VALUES (?)", [(_BIG_ROW,) for _ in range(rows)])
        with db_core._connect() as conn:
            conn.execute("DELETE FROM scratch_blob;")
        with db_core._connect() as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")


class TestGetDbSpaceStats(_DbCase):
    def test_tra_du_5_khoa_va_kieu_du_lieu(self):
        self._init_db()
        stats = db_core.get_db_space_stats()
        self.assertEqual(
            set(stats),
            {"page_count", "freelist_count", "auto_vacuum", "page_size", "freelist_ratio"},
        )
        self.assertIsInstance(stats["page_count"], int)
        self.assertIsInstance(stats["freelist_count"], int)
        self.assertIsInstance(stats["auto_vacuum"], int)
        self.assertIsInstance(stats["page_size"], int)
        self.assertIsInstance(stats["freelist_ratio"], float)
        self.assertGreater(stats["page_count"], 0)
        self.assertGreater(stats["page_size"], 0)
        self.assertIn(stats["auto_vacuum"], (0, 1, 2))
        self.assertGreaterEqual(stats["freelist_ratio"], 0.0)
        self.assertLessEqual(stats["freelist_ratio"], 1.0)

    def test_ratio_khop_so_trang_trong(self):
        self._init_db()
        self._fill_and_free(rows=2000)
        stats = db_core.get_db_space_stats()
        self.assertGreater(stats["freelist_count"], 0)
        self.assertAlmostEqual(
            stats["freelist_ratio"],
            round(stats["freelist_count"] / stats["page_count"], 4),
            places=4,
        )

    def test_db_loi_tra_ve_0_khong_raise(self):
        self._init_db()
        with patch.object(db_core, "_connect", side_effect=sqlite3.OperationalError("locked")):
            stats = db_core.get_db_space_stats()
        self.assertEqual(stats["page_count"], 0)
        self.assertEqual(stats["freelist_ratio"], 0.0)


class TestRunAutoMaintenanceVacuum(_DbCase):
    def _run_with_trace(self, **kwargs) -> tuple[str, list[str]]:
        """Chạy thật trên DB tạm, ghi lại mọi câu lệnh SQL qua trace callback."""
        statements: list[str] = []
        original_open = db_core._open_configured_connection

        def _open(path):
            conn = original_open(path)
            conn.set_trace_callback(statements.append)
            return conn

        with patch.object(db_core, "_open_configured_connection", _open):
            db_core.close_all_connections()
            result = db_core.run_auto_maintenance_vacuum(**kwargs)
        db_core.close_all_connections()
        return result, statements

    def test_full_vacuum_khi_auto_vacuum_none_va_freelist_lon(self):
        self._init_db()
        self._fill_and_free()
        before = db_core.get_db_space_stats()
        self.assertEqual(before["auto_vacuum"], 0)
        self.assertGreaterEqual(before["freelist_count"], 100)
        self.assertGreaterEqual(before["freelist_ratio"], 0.30)
        size_before = os.path.getsize(self.db_path)

        result, statements = self._run_with_trace()

        self.assertEqual(result, "full_vacuum_to_incremental")
        upper = [s.strip().upper() for s in statements]
        self.assertEqual(sum(1 for s in upper if s.startswith("VACUUM")), 1, "VACUUM phải chạy đúng 1 lần")
        # B4-06: maintenance nội bộ dùng PASSIVE để không chặn writer (TRUNCATE chỉ còn
        # dùng qua API thủ công run_wal_checkpoint).
        self.assertIn("PRAGMA WAL_CHECKPOINT(PASSIVE);", upper)
        self.assertNotIn("PRAGMA WAL_CHECKPOINT(TRUNCATE);", upper)
        self.assertIn("PRAGMA AUTO_VACUUM = INCREMENTAL;", upper)
        # Đổi auto_vacuum phải đứng trước VACUUM thì mới có hiệu lực.
        self.assertLess(upper.index("PRAGMA AUTO_VACUUM = INCREMENTAL;"), upper.index("VACUUM;"))

        after = db_core.get_db_space_stats()
        self.assertEqual(after["auto_vacuum"], 2, "VACUUM phải chuyển DB sang INCREMENTAL")
        self.assertLess(after["page_count"], before["page_count"])
        self.assertEqual(after["freelist_count"], 0)
        self.assertLess(os.path.getsize(self.db_path), size_before, "tệp .db phải nhỏ lại thật")

    def test_luot_sau_da_incremental_thi_khong_vacuum_lai(self):
        self._init_db()
        self._fill_and_free()
        self.assertEqual(db_core.run_auto_maintenance_vacuum(), "full_vacuum_to_incremental")
        result, statements = self._run_with_trace()
        self.assertEqual(result, "noop")
        self.assertNotIn("VACUUM;", [s.strip().upper() for s in statements])

    def test_incremental_khi_auto_vacuum_bang_2(self):
        raw = sqlite3.connect(self.db_path)
        try:
            raw.execute("PRAGMA auto_vacuum=INCREMENTAL;")
            raw.execute("VACUUM;")
        finally:
            raw.close()
        self._init_db()
        self._fill_and_free(rows=3000)
        before = db_core.get_db_space_stats()
        self.assertEqual(before["auto_vacuum"], 2)
        self.assertGreater(before["freelist_count"], 0)

        result = db_core.run_auto_maintenance_vacuum(pages=50)

        self.assertEqual(result, "incremental")
        after = db_core.get_db_space_stats()
        self.assertEqual(after["auto_vacuum"], 2)
        self.assertLess(after["freelist_count"], before["freelist_count"])

    def test_noop_khi_khong_co_trang_trong(self):
        self._init_db()
        stats = db_core.get_db_space_stats()
        self.assertEqual(stats["freelist_count"], 0)
        self.assertEqual(db_core.run_auto_maintenance_vacuum(), "noop")

    def test_noop_khi_duoi_nguong_cho_phep(self):
        self._init_db()
        self._fill_and_free(rows=2000)
        self.assertGreater(db_core.get_db_space_stats()["freelist_count"], 0)
        # Ngưỡng cao hơn thực tế -> không được VACUUM.
        self.assertEqual(
            db_core.run_auto_maintenance_vacuum(full_vacuum_ratio=0.99, min_free_pages=100_000),
            "noop",
        )
        self.assertEqual(db_core.get_db_space_stats()["auto_vacuum"], 0)

    def test_noop_khi_auto_vacuum_khac_0_va_2(self):
        self._init_db()
        self._fill_and_free(rows=2000)
        with patch.object(
            db_core,
            "get_db_space_stats",
            return_value={
                "page_count": 1000,
                "freelist_count": 500,
                "auto_vacuum": 1,  # FULL: SQLite tự thu hồi, không cần VACUUM tay.
                "page_size": 4096,
                "freelist_ratio": 0.5,
            },
        ):
            self.assertEqual(db_core.run_auto_maintenance_vacuum(), "noop")

    def test_loi_operational_error_khi_vacuum_khong_lam_sap_bot(self):
        conn = _TracingConnection(fail_on="VACUUM")
        stats = {
            "page_count": 1000,
            "freelist_count": 500,
            "auto_vacuum": 0,
            "page_size": 4096,
            "freelist_ratio": 0.5,
        }

        @contextlib.contextmanager
        def _fake_connect():
            yield conn

        with (
            patch.object(db_core, "get_db_space_stats", return_value=stats),
            patch.object(db_core, "_connect", _fake_connect),
        ):
            result = db_core.run_auto_maintenance_vacuum()
        self.assertEqual(result, "noop")
        self.assertIn("VACUUM;", [s.strip().upper() for s in conn.statements])

    def test_loi_operational_error_khi_incremental_khong_lam_sap_bot(self):
        conn = _TracingConnection(fail_on="PRAGMA INCREMENTAL_VACUUM")
        stats = {
            "page_count": 1000,
            "freelist_count": 500,
            "auto_vacuum": 2,
            "page_size": 4096,
            "freelist_ratio": 0.5,
        }

        @contextlib.contextmanager
        def _fake_connect():
            yield conn

        with (
            patch.object(db_core, "get_db_space_stats", return_value=stats),
            patch.object(db_core, "_connect", _fake_connect),
        ):
            self.assertEqual(db_core.run_auto_maintenance_vacuum(pages=25), "noop")
        self.assertIn("PRAGMA INCREMENTAL_VACUUM(25);", [s.strip().upper() for s in conn.statements])

    def test_tham_so_pages_duoc_dung_trong_lenh(self):
        conn = _TracingConnection()
        stats = {
            "page_count": 1000,
            "freelist_count": 500,
            "auto_vacuum": 2,
            "page_size": 4096,
            "freelist_ratio": 0.5,
        }

        @contextlib.contextmanager
        def _fake_connect():
            yield conn

        with (
            patch.object(db_core, "get_db_space_stats", return_value=stats),
            patch.object(db_core, "_connect", _fake_connect),
        ):
            self.assertEqual(db_core.run_auto_maintenance_vacuum(pages=7), "incremental")
        self.assertIn("PRAGMA INCREMENTAL_VACUUM(7);", [s.strip().upper() for s in conn.statements])


class TestWalMaintenanceLoopGoiVacuum(unittest.IsolatedAsyncioTestCase):
    async def test_vacuum_chay_sau_checkpoint_khi_toi_han(self):
        calls: list[tuple] = []
        clock = _FakeClock(0.0, step=schedulers.AUTO_VACUUM_FIRST_DELAY_SEC + 60.0)

        async def _fake_sleep(sec):
            calls.append(("sleep", sec))
            return False  # dừng vòng lặp sau 1 lượt (thay cho việc chờ 6 giờ)

        import services.db_core as dc

        with (
            patch.object(schedulers, "time", clock),
            patch.object(schedulers, "_wait_interval", _fake_sleep),
            patch.object(dc, "run_wal_checkpoint", lambda mode="PASSIVE": calls.append(("checkpoint", mode)) or (0, 0, 0)),
            patch.object(
                dc,
                "get_db_space_stats",
                lambda: calls.append(("stats",)) or {"page_count": 10, "freelist_count": 0, "auto_vacuum": 0, "page_size": 4096, "freelist_ratio": 0.0},
            ),
            patch.object(dc, "run_auto_maintenance_vacuum", lambda *a, **k: calls.append(("vacuum",)) or "noop"),
            self.assertLogs(schedulers._log.name, level="INFO") as logs,
        ):
            await schedulers.wal_maintenance_loop(_FakeBot())

        kinds = [c[0] for c in calls]
        self.assertIn("checkpoint", kinds)
        self.assertIn("vacuum", kinds)
        self.assertLess(kinds.index("checkpoint"), kinds.index("vacuum"))
        self.assertTrue(any("VACUUM-MAINT" in line for line in logs.output))
        self.assertIn(("sleep", 21600.0), calls)

    async def test_chua_toi_han_thi_khong_vacuum(self):
        calls: list[tuple] = []
        clock = _FakeClock(0.0, step=1.0)  # thời gian gần như đứng yên -> chưa tới hạn

        async def _fake_sleep(sec):
            calls.append(("sleep", sec))
            return False  # dừng vòng lặp sau 1 lượt (thay cho việc chờ 6 giờ)

        import services.db_core as dc

        with (
            patch.object(schedulers, "time", clock),
            patch.object(schedulers, "_wait_interval", _fake_sleep),
            patch.object(
                dc, "run_wal_checkpoint", lambda mode="PASSIVE": calls.append(("checkpoint", mode)) or (0, 0, 0)
            ),
            patch.object(dc, "run_auto_maintenance_vacuum", lambda *a, **k: calls.append(("vacuum",)) or "noop"),
            self.assertLogs(schedulers._log.name, level="INFO"),
        ):
            await schedulers.wal_maintenance_loop(_FakeBot())

        self.assertNotIn("vacuum", [c[0] for c in calls])
        self.assertIn("checkpoint", [c[0] for c in calls])

    async def test_nhip_vacuum_mac_dinh_la_24_gio(self):
        self.assertEqual(schedulers.AUTO_VACUUM_INTERVAL_SEC, 86400.0)


class TestSourceWiring(unittest.TestCase):
    def test_wal_loop_goi_ham_vacuum(self):
        import pathlib

        root = pathlib.Path(__file__).resolve().parent.parent
        src = (root / "services" / "schedulers.py").read_text(encoding="utf-8")
        self.assertIn("run_auto_maintenance_vacuum", src)
        self.assertIn("AUTO_VACUUM_INTERVAL_SEC", src)
        self.assertIn("[VACUUM-MAINT]", src)


if __name__ == "__main__":
    unittest.main()
