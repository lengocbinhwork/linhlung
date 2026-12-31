"""Hồi quy B4-15: phân loại lỗi Gemini theo mã, tách retry model/attempt, cooldown ngoài lock."""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core import ai_engine
from shared.app_state import reset_app_state


class FakeGeminiError(Exception):
    """Đứng thay google.genai.errors.APIError: mã nằm ở thuộc tính, không ở chuỗi."""

    def __init__(self, code: int, message: str = "boom") -> None:
        super().__init__(message)
        self.code = code
        self.status_code = code


class TestErrorClassification(unittest.TestCase):
    def test_phan_loai_theo_err_code(self):
        self.assertEqual(ai_engine._classify_gemini_error(FakeGeminiError(400)), "invalid")
        self.assertEqual(ai_engine._classify_gemini_error(FakeGeminiError(401)), "auth")
        self.assertEqual(ai_engine._classify_gemini_error(FakeGeminiError(403)), "auth")
        self.assertEqual(ai_engine._classify_gemini_error(FakeGeminiError(429)), "quota")
        self.assertEqual(ai_engine._classify_gemini_error(FakeGeminiError(503)), "transient")
        self.assertEqual(ai_engine._classify_gemini_error(FakeGeminiError(500)), "transient")

    def test_phan_loai_theo_chuoi_khi_khong_co_ma(self):
        self.assertEqual(ai_engine._classify_gemini_error(Exception("429 RESOURCE_EXHAUSTED")), "quota")
        self.assertEqual(ai_engine._classify_gemini_error(Exception("api_key_invalid")), "auth")
        self.assertEqual(ai_engine._classify_gemini_error(Exception("503 UNAVAILABLE")), "transient")

    def test_khong_nham_so_400_trong_ngu_canh_khac_la_invalid(self):
        # "max 400 characters" không phải lỗi HTTP 400 -> không được huỷ cả dãy model.
        self.assertNotEqual(ai_engine._classify_gemini_error(Exception("max 400 characters allowed")), "invalid")
        self.assertEqual(ai_engine._classify_gemini_error(Exception("HTTP 400 INVALID_ARGUMENT")), "invalid")


class TestAttemptModelRetry(unittest.TestCase):
    def setUp(self) -> None:
        reset_app_state()

    def test_retry_cung_model_khi_loi_tam_thoi(self):
        calls = {"n": 0}

        class _Models:
            async def generate_content(self, **_kw):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise FakeGeminiError(503)
                return SimpleNamespace(text="xin chào")

        client = SimpleNamespace(aio=SimpleNamespace(models=_Models()))

        async def _run():
            with patch.object(ai_engine, "get_characters_config") as cfg:
                cfg.return_value = {"characters": {}}
                return await ai_engine._attempt_model_async(
                    client, "model-x", "payload", {"temperature": 0.5}, 0
                )

        resp = asyncio.run(_run())
        self.assertEqual(getattr(resp, "text", ""), "xin chào")
        self.assertEqual(calls["n"], 2, "Lỗi tạm thời phải retry CHÍNH model đó, không nhảy model")

    def test_loi_400_dung_ngay_khong_retry(self):
        calls = {"n": 0}

        class _Models:
            async def generate_content(self, **_kw):
                calls["n"] += 1
                raise FakeGeminiError(400, "INVALID_ARGUMENT")

        client = SimpleNamespace(aio=SimpleNamespace(models=_Models()))

        async def _run():
            return await ai_engine._attempt_model_async(client, "model-x", "payload", {}, 0)

        with self.assertRaises(RuntimeError):
            asyncio.run(_run())
        self.assertEqual(calls["n"], 1, "400 là lỗi dữ liệu đầu vào: không được retry")

    def test_het_luot_retry_thi_nem_loi_goc(self):
        class _Models:
            async def generate_content(self, **_kw):
                raise FakeGeminiError(503)

        client = SimpleNamespace(aio=SimpleNamespace(models=_Models()))
        with patch.object(ai_engine, "_AI_MAX_RETRIES", 2), patch.object(
            ai_engine, "_retry_delay", lambda *_a, **_k: 0.0
        ):
            with self.assertRaises(FakeGeminiError):
                asyncio.run(ai_engine._attempt_model_async(client, "m", "p", {}, 0))


class TestPoolCooldownOutsideLock(unittest.TestCase):
    def setUp(self) -> None:
        reset_app_state()

    def test_doc_cooldown_db_khong_giu_api_pool_lock(self):
        seen: list[bool] = []

        def _fake_cooldown(_fp: str) -> float:
            seen.append(ai_engine._API_POOL_LOCK.locked())
            return 0.0

        pool = [(1, 1, SimpleNamespace())]
        with patch.object(ai_engine, "get_key_cooldown_until", _fake_cooldown):
            ai_engine._select_active_pool_entries(pool)
        self.assertTrue(seen)
        self.assertFalse(any(seen), "Truy vấn SQLite cooldown vẫn chạy trong _API_POOL_LOCK (chặn event loop)")


if __name__ == "__main__":
    unittest.main()
