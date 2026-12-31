"""Test hồi quy cho 2 lỗi Pha 2 của đợt rà soát V6.1.

1. ``deploy_panel`` phải tuần tự hoá: 2 lệnh đăng bảng chạy song song không được tạo 2 tin.
2. ``_run_taixiu_round`` khi bị huỷ (tắt bot) phải nhả ``_TAIXIU_ROUNDS`` + bật giãn cách.
"""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import asyncio
import time
import unittest

from shared import panel_publisher


class _FakeMessage:
    def __init__(self, message_id: int):
        self.id = message_id
        self.edits: list[dict] = []
        self.pins: list[str] = []

    async def edit(self, **kwargs):
        await asyncio.sleep(0)
        self.edits.append(kwargs)

    async def pin(self, reason: str = ""):
        await asyncio.sleep(0)
        self.pins.append(reason)


class _FakeChannel:
    id = 555

    def __init__(self):
        self.messages: dict[int, _FakeMessage] = {}
        self.sent = 0
        self._seq = 0

    async def send(self, **kwargs):
        await asyncio.sleep(0)  # nhường event loop: tạo điều kiện cho race
        self._seq += 1
        self.sent += 1
        msg = _FakeMessage(9000 + self._seq)
        self.messages[msg.id] = msg
        return msg

    async def fetch_message(self, message_id: int):
        await asyncio.sleep(0)
        return self.messages.get(int(message_id))


class _FakeBot:
    def __init__(self, channel: _FakeChannel):
        self.channel = channel

    def get_channel(self, channel_id: int):
        return self.channel if int(channel_id) == self.channel.id else None


class TestDeployPanelLock(unittest.IsolatedAsyncioTestCase):
    async def test_hai_lenh_dang_song_song_chi_tao_mot_tin(self):
        channel = _FakeChannel()
        bot = _FakeBot(channel)
        state: dict[str, int] = {}

        def loader() -> dict[str, int]:
            return dict(state)

        def saver(channel_id, message_id) -> bool:
            state.update({"channel_id": int(channel_id), "message_id": int(message_id)})
            return True

        results = await asyncio.gather(
            panel_publisher.deploy_panel(
                bot,
                embed=object(),
                view=object(),
                target_channel_id=channel.id,
                state_loader=loader,
                state_saver=saver,
                label="TEST",
            ),
            panel_publisher.deploy_panel(
                bot,
                embed=object(),
                view=object(),
                target_channel_id=channel.id,
                state_loader=loader,
                state_saver=saver,
                label="TEST",
            ),
        )

        self.assertEqual(channel.sent, 1, "chỉ được đăng 1 tin bảng")
        self.assertEqual(sorted(r["action"] for r in results), ["edited", "sent"])
        self.assertTrue(all(r["ok"] for r in results))
        self.assertEqual(state["message_id"], 9001)

    async def test_rebuild_van_dang_tin_moi(self):
        channel = _FakeChannel()
        bot = _FakeBot(channel)
        state = {"channel_id": channel.id, "message_id": 9001}

        first = await panel_publisher.deploy_panel(
            bot,
            embed=object(),
            view=object(),
            target_channel_id=channel.id,
            state_loader=lambda: dict(state),
            state_saver=lambda cid, mid: state.update({"message_id": int(mid)}) or True,
            label="TEST2",
        )
        second = await panel_publisher.deploy_panel(
            bot,
            embed=object(),
            view=object(),
            target_channel_id=channel.id,
            state_loader=lambda: dict(state),
            state_saver=lambda cid, mid: state.update({"message_id": int(mid)}) or True,
            rebuild=True,
            label="TEST2",
        )
        self.assertEqual(first["action"], "sent")
        self.assertEqual(second["action"], "sent")
        self.assertEqual(channel.sent, 2)


class TestTaixiuCancelCleanup(unittest.IsolatedAsyncioTestCase):
    async def test_huy_task_giua_phien_nha_phien_va_bat_gian_cach(self):
        import community.community_features as cf

        cid = 777_001
        cf._TAIXIU_ROUNDS[cid] = {
            "active": True,
            "round_no": 1,
            "round_id": "rtest",
            "end_ts": time.monotonic() + 30,
            "end_unix": int(time.time()) + 30,
            "bets": {},
        }
        cf._TAIXIU_COOLDOWN_UNTIL.pop(cid, None)
        try:
            task = asyncio.create_task(cf._run_taixiu_round(_FakeChannel(), cid, 1))
            await asyncio.sleep(0.01)  # để task vào asyncio.sleep(20)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertNotIn(cid, cf._TAIXIU_ROUNDS)
            self.assertGreater(cf._TAIXIU_COOLDOWN_UNTIL.get(cid, 0), time.monotonic())
        finally:
            cf._TAIXIU_ROUNDS.pop(cid, None)
            cf._TAIXIU_COOLDOWN_UNTIL.pop(cid, None)


if __name__ == "__main__":
    unittest.main()
