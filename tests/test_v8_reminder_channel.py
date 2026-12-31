"""Hồi quy: sự kiện "Giải Đấu Bang Hội" tối Thứ Bảy phải nhắc ở kênh Chat chung.

Chỉ sự kiện có khai báo ``channel_id`` mới đổi kênh; mọi nhắc nhở khác (và auto_chat)
vẫn ở ``AI_TEAM_CHANNEL_ID`` — đúng yêu cầu vận hành, không nới rộng phạm vi.
"""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import asyncio
import json
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import services.schedulers as schedulers

ROOT = Path(__file__).resolve().parents[1]
EVENTS_FILE = ROOT / "data" / "events_data.json"
CHAT_CHUNG_ID = 1576380046506205194
AI_TEAM_ID = 1111111111111111111
VN_TZ = timezone(timedelta(hours=7))
SAT_1950 = datetime(2026, 12, 26, 19, 50, 10, tzinfo=VN_TZ)  # 26/12/2026 là Thứ Bảy


def _event(eid: str, *, channel_id: int | None = None, free_turns: int = 0) -> dict:
    ev = {
        "id": eid,
        "days": ["sat"],
        "at": "19:50",
        "messages": [["char_1", "Nhắc lịch sự kiện."]],
        "free_chat_turns": free_turns,
        "free_chat_delay_sec": 3,
        "delay_sec": 1,
        "reminder_active_duration_sec": 0,
    }
    if channel_id is not None:
        ev["channel_id"] = channel_id
    return ev


class _ClosableBot:
    """Bot giả: đóng ngay sau khi sự kiện chạy xong để vòng lặp thoát."""

    def __init__(self) -> None:
        self.closed = False

    async def wait_until_ready(self) -> None:
        return None

    def is_closed(self) -> bool:
        return self.closed


class _ClosingLock:
    """``async with event_dispatch_lock`` nhưng đánh dấu bot đóng khi ra khỏi khối."""

    def __init__(self, bot: _ClosableBot) -> None:
        self.bot = bot

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.bot.closed = True
        return False


def _run_reminder(events: list[dict], *, ai_team_id: int = AI_TEAM_ID):
    """Chạy đúng 1 vòng ``guild_reminder_loop`` với dữ liệu/ thời gian giả lập."""

    bot = _ClosableBot()
    sent_webhook = AsyncMock(return_value=True)
    spoke = AsyncMock(return_value=False)
    ev_data = {
        "GUILD_REMINDER_EVENTS": events,
        "reminder_active_duration_sec": 0,
        "reminder_grace_minutes": 5,
        "bangchien": {"role_id": 999},
    }
    chars = {
        "characters": {
            "char_1": {"name": "Jessica"},
            "char_2": {"name": "Mị Tỷ"},
        },
        "VN_STOPWORDS": set(),
    }

    async def _run() -> None:
        with patch.object(schedulers, "get_events_data", return_value=ev_data), patch.object(
            schedulers, "vn_now", return_value=SAT_1950
        ), patch.object(schedulers, "get_characters_config", return_value=chars), patch.object(
            schedulers, "AI_TEAM_CHANNEL_ID", ai_team_id
        ), patch.object(
            schedulers, "WATCH_CHANNEL_ID", CHAT_CHUNG_ID
        ), patch.object(
            schedulers, "send_webhook", sent_webhook
        ), patch.object(
            schedulers, "speak_as", spoke
        ), patch.object(
            schedulers, "cleanup_stale_unpinned_knowledge", lambda *a, **k: 0
        ), patch.object(
            schedulers, "append_memory", lambda *a, **k: None
        ), patch.object(
            schedulers, "format_relevant_knowledge", lambda *a, **k: ""
        ), patch.object(
            schedulers, "_load_json_set_sync", lambda *a, **k: set()
        ), patch.object(
            schedulers, "_save_json_set_sync", lambda *a, **k: None
        ), patch.object(
            schedulers, "event_dispatch_lock", _ClosingLock(bot)
        ), patch.object(
            schedulers.asyncio, "sleep", AsyncMock()
        ):
            await asyncio.wait_for(schedulers.guild_reminder_loop(bot), timeout=10)

    asyncio.run(_run())
    return sent_webhook, spoke


class TestReminderTargetChannel(unittest.TestCase):
    def test_event_co_channel_id_dung_kenh_do(self):
        sent, _ = _run_reminder([_event("giai_dau_bang_hoi_sat", channel_id=CHAT_CHUNG_ID)])
        sent.assert_awaited()
        self.assertEqual(sent.await_args.kwargs["target_channel_id"], CHAT_CHUNG_ID)

    def test_event_khong_khai_bao_channel_id_ve_ai_team(self):
        sent, _ = _run_reminder([_event("giai_cuu_my_nhan_next_sat")])
        sent.assert_awaited()
        self.assertEqual(sent.await_args.kwargs["target_channel_id"], AI_TEAM_ID)

    def test_ai_team_rong_thi_fallback_watch_channel(self):
        sent, _ = _run_reminder([_event("su_kien_mac_dinh")], ai_team_id=0)
        sent.assert_awaited()
        self.assertEqual(sent.await_args.kwargs["target_channel_id"], CHAT_CHUNG_ID)

    def test_tro_chuyen_noi_tiep_van_o_kenh_ai_team(self):
        # Kênh chung chỉ nhận thông báo + tag vai trò; các lượt trò chuyện ở lại AI team.
        sent, spoke = _run_reminder(
            [_event("giai_dau_bang_hoi_sat", channel_id=CHAT_CHUNG_ID, free_turns=1)]
        )
        self.assertEqual(sent.await_args.kwargs["target_channel_id"], CHAT_CHUNG_ID)
        spoke.assert_awaited()
        self.assertEqual(spoke.await_args.kwargs["target_channel_id"], AI_TEAM_ID)
        self.assertEqual(spoke.await_args.kwargs["log_tag"], "REMINDER_CHAT")

    def test_su_kien_co_the_khai_bao_kenh_tro_chuyen_rieng(self):
        ev = _event("giai_dau_bang_hoi_sat", channel_id=CHAT_CHUNG_ID, free_turns=1)
        ev["chat_channel_id"] = 2222222222222222222
        _, spoke = _run_reminder([ev])
        self.assertEqual(spoke.await_args.kwargs["target_channel_id"], 2222222222222222222)

    def test_du_lieu_that_chi_su_kien_giai_dau_co_channel_id(self):
        data = json.loads(EVENTS_FILE.read_text(encoding="utf-8"))
        by_id = {str(ev.get("id")): ev for ev in data.get("GUILD_REMINDER_EVENTS") or []}
        target = by_id["giai_dau_bang_hoi_sat"]
        self.assertEqual(int(target.get("channel_id") or 0), CHAT_CHUNG_ID)
        self.assertEqual(target.get("days"), ["sat"])
        self.assertEqual(target.get("at"), "19:50")
        others = [eid for eid, ev in by_id.items() if eid != "giai_dau_bang_hoi_sat" and ev.get("channel_id")]
        self.assertEqual(others, [], "Không được đổi kênh của sự kiện khác")
        self.assertTrue(data.get("HOLIDAY_EVENTS"), "HOLIDAY_EVENTS phải còn nguyên")


if __name__ == "__main__":
    unittest.main()
