"""Chốt chặn (ratchet) cho Giai đoạn 2: không để `except Exception` bùng phát trở lại.

Roadmap yêu cầu giảm ≥50% số handler rộng so với baseline 97. Sau khi thu hẹp
theo DB / I/O / Discord / JSON, ngưỡng được chốt ở 30 để có dư địa nhỏ nhưng
không cho phép quay lại thói quen cũ.
"""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIR_PARTS = {"tests", "__pycache__", ".git", ".venv", "venv", "data", "logs", "chat_logs", "backups"}
BROAD_EXCEPT_RE = re.compile(r"^\s*except\s+Exception\b", re.MULTILINE)
BASELINE = 97
# 30 khối cũ + 2 khối mới ở ranh giới SDK Gemini (`core/ai_engine._attempt_model_async/_sync`)
# — SDK không có base exception ổn định nên buộc phải bắt rộng tại đúng ranh giới đó.
MAX_ALLOWED = 32


def _production_files():
    for p in ROOT.rglob("*.py"):
        rel = p.relative_to(ROOT)
        if any(part in SKIP_DIR_PARTS for part in rel.parts):
            continue
        yield rel, p


def count_broad_handlers() -> dict[str, int]:
    counts: dict[str, int] = {}
    for rel, p in _production_files():
        n = len(BROAD_EXCEPT_RE.findall(p.read_text(encoding="utf-8", errors="ignore")))
        if n:
            counts[str(rel)] = n
    return counts


class TestNarrowExceptions(unittest.TestCase):
    def test_giam_it_nhat_50_phan_tram_handler_rong(self):
        total = sum(count_broad_handlers().values())
        self.assertLessEqual(
            total,
            BASELINE // 2,
            f"Còn {total} `except Exception` — roadmap yêu cầu ≤ {BASELINE // 2}.",
        )

    def test_nguong_ratchet_hien_tai(self):
        counts = count_broad_handlers()
        total = sum(counts.values())
        self.assertLessEqual(
            total,
            MAX_ALLOWED,
            f"Số `except Exception` tăng lên {total} (ngưỡng {MAX_ALLOWED}). Chi tiết: {counts}",
        )

    def test_nhom_exception_dung_chung_ton_tai(self):
        from shared import errors

        for name in (
            "NET_ERRORS",
            "JSON_ERRORS",
            "DB_ERRORS",
            "DB_IO_ERRORS",
            "DISCORD_ERRORS",
            "DISCORD_VIEW_ERRORS",
        ):
            group = getattr(errors, name)
            self.assertIsInstance(group, tuple, name)
            self.assertTrue(group, name)

    def test_loi_lap_trinh_khong_bi_nuot_o_lop_db_va_discord(self):
        """Các module trọng yếu phải bắt lỗi cụ thể, không phải Exception trần."""
        ch_src = (ROOT / "services/channel_handlers.py").read_text(encoding="utf-8")
        self.assertIn("except DISCORD_ERRORS", ch_src)
        self.assertIn("except NET_ERRORS", ch_src)
        self.assertIn("except JSON_ERRORS", ch_src)

        bot_src = (ROOT / "core/bot.py").read_text(encoding="utf-8")
        self.assertIn("except DB_ERRORS", bot_src)
        self.assertIn("except DISCORD_ERRORS", bot_src)

        core_src = (ROOT / "community/community_core.py").read_text(encoding="utf-8")
        self.assertIn("except DB_ERRORS", core_src)

        store_src = (ROOT / "economy/economy_games_service.py").read_text(encoding="utf-8")
        self.assertIn("except (ValueError, TypeError)", store_src)


if __name__ == "__main__":
    unittest.main()
