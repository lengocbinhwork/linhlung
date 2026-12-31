"""T12c: backoff mũ + jitter, metrics AI và circuit breaker pool key."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import unittest
from unittest.mock import patch

from core import ai_engine
from shared.app_state import reset_app_state


class TestBackoff(unittest.TestCase):
    def setUp(self):
        reset_app_state()

    def test_loi_tam_thoi_tra_ve_delay_trong_khoang_jitter(self):
        for attempt in (0, 1, 2):
            with patch.object(ai_engine.random, "uniform", return_value=1.0):
                delay = ai_engine._retry_delay(attempt, Exception("503 UNAVAILABLE"))
            self.assertAlmostEqual(delay, 0.6 * (2**attempt), places=4)

    def test_jitter_nam_trong_bien_do(self):
        delays = [ai_engine._retry_delay(0, Exception("timeout")) for _ in range(30)]
        self.assertTrue(all(0.48 <= d <= 0.72 for d in delays), delays)

    def test_gioi_han_tran_backoff(self):
        with patch.object(ai_engine.random, "uniform", return_value=1.0):
            self.assertEqual(ai_engine._retry_delay(20, Exception("overloaded")), 8.0)

    def test_loi_khong_tam_thoi_khong_backoff(self):
        self.assertEqual(ai_engine._retry_delay(0, Exception("400 INVALID_ARGUMENT")), 0.0)
        self.assertEqual(ai_engine._retry_delay(0, Exception("api_key_invalid")), 0.0)

    def test_ghi_nhan_metrics(self):
        ai_engine._record_ai_metric(120.0)
        ai_engine._record_ai_metric(80.0)
        m = ai_engine.get_ai_metrics()
        self.assertEqual(m["ai_calls_total"], 2)
        self.assertEqual(m["ai_latency_ms_count"], 2)
        self.assertAlmostEqual(m["ai_latency_ms_sum"], 200.0)

    def test_circuit_breaker_bat_khi_toan_bo_key_cooldown(self):
        class FakeClient:
            pass

        cli = FakeClient()
        with patch.object(ai_engine, "get_key_cooldown_until", return_value=0):
            ai_engine._API_KEY_COOLDOWN_UNTIL[id(cli)] = ai_engine.time.monotonic() + 300
            try:
                active = ai_engine._select_active_pool_entries([(0, 1, cli)])
                self.assertEqual(len(active), 1)  # vẫn fallback key hết hạn sớm nhất
                self.assertTrue(ai_engine.get_state().ai_circuit_open)
            finally:
                ai_engine._API_KEY_COOLDOWN_UNTIL.pop(id(cli), None)

    def test_circuit_breaker_tat_khi_con_key_hoat_dong(self):
        class FakeClient:
            pass

        cli = FakeClient()
        with patch.object(ai_engine, "get_key_cooldown_until", return_value=0):
            ai_engine._API_KEY_COOLDOWN_UNTIL.pop(id(cli), None)
            ai_engine._select_active_pool_entries([(0, 1, cli)])
        self.assertFalse(ai_engine.get_state().ai_circuit_open)


if __name__ == "__main__":
    unittest.main()
