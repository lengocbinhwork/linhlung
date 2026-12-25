"""Trạng thái tiến trình dùng chung (T12a): gom các biến global rời rạc vào một chỗ để reset khi test.

Trước đây mỗi module tự giữ biến global (``_TAIXIU_ROUND_SEQ``, ``_TRAFFIC_COUNTER``,
``_API_RR_CURSOR``, ``_ROLLING_SUMMARY_CACHE``, ``last_random_chat_ts``) nên test rất khó
cô lập. Tất cả nay đọc/ghi qua ``get_state()``.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class AppState:
    """Biến đổi theo thời gian chạy; KHÔNG chứa dữ liệu bền (DB là nguồn sự thật)."""

    taixiu_round_seq: int = 0
    traffic_counter: int = 1
    api_rr_cursor: int = 0
    rolling_summary_cache: str = ""
    last_random_chat_ts: float = 0.0
    ai_circuit_open: bool = False
    ai_calls_total: int = 0
    ai_latency_ms_sum: float = 0.0
    ai_latency_ms_count: int = 0
    extra: dict[str, float] = field(default_factory=dict)


_STATE = AppState()


def get_state() -> AppState:
    """Singleton trạng thái của tiến trình bot."""
    return _STATE


def reset_app_state() -> AppState:
    """Đưa toàn bộ trạng thái về mặc định (dùng trong setUp/tearDown của test)."""
    global _STATE
    _STATE = AppState()
    return _STATE
