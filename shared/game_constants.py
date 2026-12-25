"""Hằng số mini-game thuần dùng chung giữa economy và community (0 phụ thuộc tầng trên)."""
from __future__ import annotations

import random
import secrets
from typing import Any

ID_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"


def gen_short_id(prefix: str = "", length: int = 6) -> str:
    """Sinh mã định danh ngắn (round_id, mã lì xì...) bằng ``secrets`` (không đoán được).

    Dùng chung cho community_games / game_panels / economy_plus thay vì 3 bản sao
    ``random.choices(...)`` trước đây — ``random`` là PRNG tất định nên kẻ xấu có thể
    đoán mã lì xì/phiên cược.
    """
    n = max(1, min(64, int(length)))
    return str(prefix or "") + "".join(secrets.choice(ID_ALPHABET) for _ in range(n))

TRAFFIC_LIGHTS: dict[str, dict[str, Any]] = {
    "xanh": {"label": "Xanh", "emoji": "🟢", "mult": 1.9, "weight": 50, "pct": "50%"},
    "vang": {"label": "Vàng", "emoji": "🟡", "mult": 3.2, "weight": 30, "pct": "30%"},
    "do": {"label": "Đỏ", "emoji": "🔴", "mult": 6.5, "weight": 15, "pct": "15%"},
    "no": {"label": "NỔ", "emoji": "⚡", "mult": 15.0, "weight": 5, "pct": "5%"},
}


def _roll_traffic_light() -> str:
    keys = list(TRAFFIC_LIGHTS.keys())
    weights = [TRAFFIC_LIGHTS[k]["weight"] for k in keys]
    return random.choices(keys, weights=weights, k=1)[0]
