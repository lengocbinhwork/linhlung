"""Test cho 2 bảng Persistent View mới: **Giải Trí Đường** và **Tra Cứu**.

Bao phủ các yêu cầu của bản nâng cấp "bảng nút trung tâm":

1. Persistent View ``timeout=None`` với ``custom_id`` cố định, duy nhất, ≤ 100 ký tự.
2. Lưới nút hợp lệ: ≤ 5 nút/hàng, ≤ 5 hàng, ≤ 25 nút/bảng.
3. Không có nút/lệnh **quản trị** nào trong bảng người chơi.
4. Đăng bảng: Giải trí mặc định ``GOSSIP_CHANNEL_ID``; Tra cứu ưu tiên
   ``LOOKUP_CHANNEL_ID`` và lùi về kênh hiện tại khi chưa cấu hình.
5. Lưới bản đồ phân trang khi > 20 mục; tra chi tiết có dự phòng khi FTS rỗng.
6. Kết quả lệnh trên bảng luôn **ephemeral**; chỉ ``sanxin`` công khai + tự xoá 900s.
7. Slash command ``/setup_game_panel`` và ``/setup_lookup_panel`` đã đăng ký.
"""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import core.commands as cmd_mod
import core.lookup_service as lookup_service
import core.game_hub_panel as gamehub
import core.lookup_hub_panel as lookuphub
from shared.interaction_shim import PUBLIC_DELETE_AFTER

ROOT = Path(__file__).resolve().parent.parent


# ==============================================================================
# Discord giả lập tối giản
# ==============================================================================
class _FakeMessage:
    _next_id = 1000

    def __init__(self, content=None, kwargs=None):
        _FakeMessage._next_id += 1
        self.id = _FakeMessage._next_id
        self.content = content
        self.kwargs = kwargs or {}
        self.edits = []
        self.pin_count = 0

    async def edit(self, **kwargs):
        self.edits.append(kwargs)

    async def pin(self, reason=None):
        self.pin_count += 1


class _FakeResponse:
    def __init__(self):
        self.done = False
        self.deferred = []
        self.sent = []
        self.edits = []
        self.modals = []

    def is_done(self):
        return self.done

    async def defer(self, **kwargs):
        self.done = True
        self.deferred.append(kwargs)

    async def send_message(self, content=None, **kwargs):
        self.done = True
        self.sent.append((content, kwargs))

    async def edit_message(self, content=None, **kwargs):
        self.done = True
        self.edits.append((content, kwargs))
        return True

    async def send_modal(self, modal):
        self.done = True
        self.modals.append(modal)


class _FakeFollowup:
    def __init__(self):
        self.sent = []

    async def send(self, content=None, **kwargs):
        message = _FakeMessage(content, kwargs)
        self.sent.append((content, kwargs))
        return message


class _FakeChannel:
    def __init__(self, channel_id=777, existing=None):
        self.id = channel_id
        self.sent = []
        self.fetched = []
        self._existing = existing

    async def send(self, content=None, **kwargs):
        message = _FakeMessage(content, kwargs)
        self.sent.append((content, kwargs))
        return message

    async def fetch_message(self, message_id):
        self.fetched.append(message_id)
        return self._existing


class _FakeInteraction:
    def __init__(self, user_id=1234, channel=None):
        self.user = SimpleNamespace(id=user_id, display_name=f"User{user_id}", name=f"User{user_id}")
        self.channel = channel or _FakeChannel()
        self.channel_id = self.channel.id
        self.guild = None
        self.client = None
        self.response = _FakeResponse()
        self.followup = _FakeFollowup()
        self.edits = []
        self.message = None

    async def original_response(self):
        return _FakeMessage()

    async def edit_original_response(self, **kwargs):
        self.edits.append(kwargs)


class _FakeBot:
    def __init__(self, channel=None):
        self._channel = channel or _FakeChannel()
        self.views = []
        self.channel_lookups = []

    def get_channel(self, channel_id):
        self.channel_lookups.append(int(channel_id))
        return self._channel if int(channel_id) == int(self._channel.id) else None

    def add_view(self, view):
        self.views.append(view)


def _run(coro):
    return asyncio.run(coro)


# ==============================================================================
# 1. CUSTOM ID / BỐ CỤC NÚT
# ==============================================================================
class TestPersistentViews(unittest.TestCase):
    def test_game_hub_is_persistent_with_unique_short_ids(self):
        view = gamehub.GameHubView("main")
        self.assertIsNone(view.timeout, "Bảng chính phải là Persistent View (timeout=None)")
        ids = [child.custom_id for child in view.children]
        self.assertEqual(len(ids), len(set(ids)), "custom_id phải duy nhất")
        for cid in ids:
            self.assertTrue(cid.startswith(gamehub.GAMEHUB_ID_PREFIX), cid)
            self.assertLessEqual(len(cid), 100, cid)
            self.assertNotIn("_", cid, f"custom_id không dùng dấu gạch dưới: {cid}")

    def test_lookup_hub_is_persistent_with_unique_short_ids(self):
        view = lookuphub.LookupHubView("main")
        self.assertIsNone(view.timeout)
        ids = [child.custom_id for child in view.children]
        self.assertEqual(len(ids), len(set(ids)))
        for cid in ids:
            self.assertTrue(cid.startswith(lookuphub.LOOKUPHUB_ID_PREFIX), cid)
            self.assertLessEqual(len(cid), 100, cid)
            self.assertNotIn("_", cid.replace("linhlung:lookuphub:cats:", "").replace(
                "linhlung:lookuphub:maps:", ""
            ).replace("thanh_tuu", "").replace("tham_hiem", "").replace("cot_truyen", "").replace(
                "dau_chan", ""
            ).replace("phong_vat", "").replace("nghe_nghiep", ""), f"custom_id lạ: {cid}")

    def test_grid_limits_every_view(self):
        views = [gamehub.GameHubView(k) for k in gamehub.BUTTONS_BY_KIND]
        views += [lookuphub.LookupHubView("main"), lookuphub.LookupHubView("cats")]
        views += [lookuphub.LookupHubView("maps", "ky_ngo", 0)]
        for view in views:
            self.assertLessEqual(len(view.children), 25, "tối đa 25 nút/bảng")
            rows: dict[int, int] = {}
            for child in view.children:
                self.assertLessEqual(child.row, 4, "tối đa 5 hàng (row 0..4)")
                self.assertTrue(str(child.label or "").strip(), "nút phải có nhãn")
                rows[child.row] = rows.get(child.row, 0) + 1
            for row, count in rows.items():
                self.assertLessEqual(count, 5, f"hàng {row} có {count} nút (>5)")

    def test_sub_views_have_timeout(self):
        for kind in ("daily", "work", "economy", "mini"):
            self.assertIsNotNone(gamehub.GameHubView(kind).timeout)
        self.assertIsNotNone(lookuphub.LookupHubView("cats").timeout)
        self.assertIsNotNone(lookuphub.LookupHubView("maps", "ky_ngo").timeout)


class TestActionCoverage(unittest.TestCase):
    def test_every_game_button_has_a_handler(self):
        allowed = {"back", "cmd", "help", "job:home", "job:hub", "public:sanxin", "quickbet"}
        prefixes = ("sub:", "minigame:", "modal:")
        for kind, specs in gamehub.BUTTONS_BY_KIND.items():
            keys = [spec.key for spec in specs]
            self.assertEqual(len(keys), len(set(keys)), f"{kind}: nút trùng key")
            for spec in specs:
                action = spec.action
                self.assertTrue(
                    action in allowed or action in gamehub.MODALS or action.startswith(prefixes),
                    f"{kind}/{spec.key}: hành động chưa được xử lý ({action})",
                )
                if action == "cmd":
                    self.assertTrue(spec.command, f"{kind}/{spec.key}: nút lệnh thiếu câu lệnh")

    def test_every_lookup_button_has_a_handler(self):
        allowed = {"back", "cats", "cmd", "event", "grid", "help", "jobs", "map", "page", "topic"}
        prefixes = ("bxh:", "modal:")
        names = [f"M{i}" for i in range(22)]
        groups = {
            "main": list(lookuphub.MAIN_BUTTONS),
            "cats": list(lookuphub.CATEGORY_BUTTONS),
            "grid-0": list(lookuphub.build_map_grid_buttons("ky_ngo", 0, names)),
            "grid-1": list(lookuphub.build_map_grid_buttons("ky_ngo", 1, names)),
        }
        for group, specs in groups.items():
            keys = [spec.key for spec in specs]
            self.assertEqual(len(keys), len(set(keys)), f"{group}: nút trùng key")
            for spec in specs:
                action = spec.action
                self.assertTrue(
                    action in allowed or action.startswith(prefixes),
                    f"{group}/{spec.key}: hành động chưa được xử lý ({action})",
                )
                if action == "cmd":
                    self.assertTrue(spec.command, f"{group}/{spec.key}: nút lệnh thiếu câu lệnh")

    def test_no_duplicate_currency_keys(self):
        for module in (gamehub, lookuphub):
            for spec in getattr(module, "MAIN_BUTTONS", ()):
                self.assertNotIn("_", spec.key, f"khóa nội bộ không dùng dấu gạch dưới: {spec.key}")


class TestModals(unittest.TestCase):
    def test_every_modal_is_valid(self):
        for action, factory in gamehub.MODALS.items():
            modal = factory()
            self.assertLessEqual(len(modal.title or ""), 45, f"{action}: tiêu đề modal quá dài")
            self.assertTrue(1 <= len(modal.children) <= 5, f"{action}: sai số thành phần")
            for child in modal.children:
                label = getattr(child, "label", None)
                if label is not None:
                    self.assertLessEqual(len(str(label)), 45, f"{action}: nhãn ô nhập quá dài")
                self.assertTrue(str(getattr(child, "custom_id", "") or ""), f"{action}: thiếu custom_id")
                self.assertLessEqual(len(str(child.custom_id)), 100)

    def test_modals_use_unique_ids_across_instances(self):
        # discord.py lưu modal theo ``Modal.custom_id``: hai người mở cùng lúc phải khác nhau,
        # nếu không phiên sau sẽ ghi đè phiên trước trong ViewStore.
        a = gamehub.MODALS["modal:mua"]()
        b = gamehub.MODALS["modal:mua"]()
        self.assertTrue(a.custom_id and b.custom_id)
        self.assertNotEqual(a.custom_id, b.custom_id, "modal dùng chung không được trùng custom_id")
        self.assertLessEqual(len(a.custom_id), 100)

    def test_lookup_modals_exist(self):
        self.assertTrue(callable(lookuphub.AIQuestionModal))
        self.assertTrue(callable(lookuphub.KeywordModal))


class TestNoAdminButtons(unittest.TestCase):
    def _all_specs(self):
        specs = []
        for group in gamehub.BUTTONS_BY_KIND.values():
            specs.extend(group)
        specs.extend(lookuphub.MAIN_BUTTONS)
        specs.extend(lookuphub.CATEGORY_BUTTONS)
        specs.extend(lookuphub.build_map_grid_buttons("ky_ngo", 0, ["A", "B"]))
        return specs

    def test_no_admin_commands_in_hubs(self):
        admin_exact = set(cmd_mod.ADMIN_GROUP_CMDS)
        for spec in self._all_specs():
            command = str(getattr(spec, "command", "") or "").strip().lower()
            if not command:
                continue
            token = command.split()[0]
            self.assertNotIn(token, admin_exact, f"nút chứa lệnh quản trị: {token}")
            for prefix in cmd_mod.ADMIN_GROUP_PREFIXES:
                self.assertFalse(command.startswith(prefix.strip()), f"nút chứa lệnh quản trị: {command}")
            for prefix in gamehub.ADMIN_COMMAND_PREFIXES + lookuphub.ADMIN_COMMAND_PREFIXES:
                self.assertFalse(token.startswith(prefix), f"nút chứa lệnh quản trị: {token}")

    def test_no_admin_import_in_hub_views(self):
        for module in (gamehub, lookuphub):
            source = Path(module.__file__).read_text(encoding="utf-8")
            self.assertNotIn("run_admin_command", source)
            self.assertNotIn("is_admin_user", source, "bảng người chơi không được yêu cầu quyền admin")


# ==============================================================================
# 2. ĐĂNG BẢNG
# ==============================================================================
class TestPublishPanels(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_game = os.path.join(self.tmp.name, "gamehub_state.json")
        self.state_lookup = os.path.join(self.tmp.name, "lookuphub_state.json")
        self._p1 = patch.object(gamehub, "GAMEHUB_STATE_FILE", self.state_game)
        self._p2 = patch.object(lookuphub, "LOOKUPHUB_STATE_FILE", self.state_lookup)
        self._p1.start()
        self._p2.start()

    def tearDown(self):
        self._p1.stop()
        self._p2.stop()
        self.tmp.cleanup()

    def test_publish_game_panel_defaults_to_gossip_channel(self):
        bot = _FakeBot(_FakeChannel(555))
        with patch.object(gamehub, "GOSSIP_CHANNEL_ID", 555):
            result = _run(gamehub.publish_game_panel(bot))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["channel_id"], 555)
        self.assertEqual(result["action"], "sent")
        self.assertTrue(result["pinned"])
        self.assertEqual(len(bot._channel.sent), 1, "chỉ đăng 1 tin")
        sent_kwargs = bot._channel.sent[0][1]
        self.assertIn("embed", sent_kwargs)
        self.assertIn("view", sent_kwargs)
        self.assertIsNone(sent_kwargs["view"].timeout)
        with open(self.state_game, encoding="utf-8") as fh:
            state = json.load(fh)
        self.assertEqual(state["channel_id"], 555)
        self.assertEqual(state["message_id"], result["message_id"])

    def test_publish_edits_existing_panel_and_repins(self):
        existing = _FakeMessage("cũ")
        channel = _FakeChannel(555, existing=existing)
        bot = _FakeBot(channel)
        with open(self.state_game, "w", encoding="utf-8") as fh:
            json.dump({"channel_id": 555, "message_id": existing.id}, fh)
        with patch.object(gamehub, "GOSSIP_CHANNEL_ID", 555):
            result = _run(gamehub.publish_game_panel(bot))
        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "edited")
        self.assertEqual(len(channel.sent), 0, "không được đăng tin mới")
        self.assertEqual(len(existing.edits), 1)
        self.assertEqual(existing.pin_count, 1)
        self.assertEqual(result["pinned"], True)

    def test_publish_rebuild_sends_new_message(self):
        existing = _FakeMessage("cũ")
        channel = _FakeChannel(555, existing=existing)
        bot = _FakeBot(channel)
        with open(self.state_game, "w", encoding="utf-8") as fh:
            json.dump({"channel_id": 555, "message_id": existing.id}, fh)
        with patch.object(gamehub, "GOSSIP_CHANNEL_ID", 555):
            result = _run(gamehub.publish_game_panel(bot, rebuild=True))
        self.assertEqual(result["action"], "sent")
        self.assertEqual(len(channel.sent), 1)
        self.assertEqual(len(existing.edits), 0)

    def test_publish_game_panel_fails_without_channel(self):
        bot = _FakeBot(_FakeChannel(555))
        with patch.object(gamehub, "GOSSIP_CHANNEL_ID", 0):
            result = _run(gamehub.publish_game_panel(bot))
        self.assertFalse(result["ok"])
        self.assertIn("kênh", result["error"].lower())

    def test_lookup_prefers_lookup_channel_id(self):
        bot = _FakeBot(_FakeChannel(777))
        with patch.object(lookuphub, "LOOKUP_CHANNEL_ID", 777):
            result = _run(lookuphub.publish_lookup_panel(bot, fallback_channel_id=999))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["channel_id"], 777)

    def test_lookup_falls_back_to_current_channel(self):
        bot = _FakeBot(_FakeChannel(999))
        with patch.object(lookuphub, "LOOKUP_CHANNEL_ID", 0):
            result = _run(lookuphub.publish_lookup_panel(bot, fallback_channel_id=999))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["channel_id"], 999)

    def test_lookup_without_any_channel_fails_cleanly(self):
        bot = _FakeBot(_FakeChannel(999))
        with patch.object(lookuphub, "LOOKUP_CHANNEL_ID", 0):
            result = _run(lookuphub.publish_lookup_panel(bot))
        self.assertFalse(result["ok"])
        self.assertIn("kênh", result["error"].lower())

    def test_register_views(self):
        bot = _FakeBot()
        self.assertTrue(gamehub.register_game_hub_view(bot))
        self.assertTrue(lookuphub.register_lookup_hub_view(bot))
        self.assertEqual(len(bot.views), 2)
        for view in bot.views:
            self.assertIsNone(view.timeout)

    def test_ensure_lookup_skips_when_not_configured(self):
        bot = _FakeBot()
        with patch.object(lookuphub, "LOOKUP_CHANNEL_ID", 0):
            result = _run(lookuphub.ensure_lookup_hub_panel(bot))
        self.assertFalse(result["ok"])
        self.assertTrue(result.get("skipped"))
        self.assertEqual(len(bot._channel.sent), 0)


# ==============================================================================
# 3. LƯỚI BẢN ĐỒ + TRA CHI TIẾT
# ==============================================================================
class TestMapGrid(unittest.TestCase):
    def test_page_count_and_pagination(self):
        names = [f"Bản đồ {i:02d}" for i in range(22)]
        self.assertEqual(lookuphub.map_page_count(names), 2)
        first = lookuphub.build_map_grid_buttons("ky_ngo", 0, names)
        maps_first = [s for s in first if s.action == "map"]
        self.assertEqual(len(maps_first), 20, "trang 1 tối đa 20 bản đồ")
        nav_first = {s.key for s in first if s.action != "map"}
        self.assertIn("navsau", nav_first)
        self.assertNotIn("navtruoc", nav_first)

        second = lookuphub.build_map_grid_buttons("ky_ngo", 1, names)
        maps_second = [s for s in second if s.action == "map"]
        self.assertEqual(len(maps_second), 2)
        nav_second = {s.key for s in second if s.action != "map"}
        self.assertIn("navtruoc", nav_second)
        self.assertIn("quaylai", nav_second)
        self.assertEqual(maps_second[0].map_name, names[20])
        self.assertLessEqual(len(second), 25)

    def test_single_page_has_no_nav_buttons(self):
        names = [f"M{i}" for i in range(5)]
        specs = lookuphub.build_map_grid_buttons("ky_ngo", 0, names)
        self.assertTrue(all(s.action == "map" for s in specs[:-1]))
        self.assertEqual(specs[-1].key, "quaylai")

    def test_page_is_clamped(self):
        names = [f"M{i}" for i in range(5)]
        specs = lookuphub.build_map_grid_buttons("ky_ngo", 99, names)
        self.assertEqual(specs[0].map_name, "M0")

    def test_real_data_lists_maps(self):
        names = lookup_service.list_map_names("ky_ngo")
        self.assertGreaterEqual(len(names), 10)
        self.assertIn("Bạch Đế Thành", names)

    def test_map_detail_falls_back_to_json_when_fts_empty(self):
        with patch.object(lookup_service, "search_fts", lambda *a, **k: []):
            text = lookup_service.build_map_detail_text("ky_ngo", "Bạch Đế Thành")
        self.assertIn("BẠCH ĐẾ THÀNH", text)
        self.assertIn("Lộ Phi Lưu Ngân", text)
        self.assertLessEqual(len(text), 4000)

    def test_map_detail_unknown_map_is_friendly(self):
        text = lookup_service.build_map_detail_text("ky_ngo", "Không Có Bản Đồ Này")
        self.assertIn("Chưa có dữ liệu", text)


# ==============================================================================
# 4. EPHEMERAL / NGOẠI LỆ CÔNG KHAI
# ==============================================================================
class TestGameHubRuntimePaths(unittest.TestCase):
    """Đường chạy thật của nút (không chỉ kiểm tra bảng mô tả)."""

    def test_open_taixiu_goi_view_khong_tham_so_la(self):
        """Nút Tài Xỉu phải gọi ``_make_taixiu_view(channel)`` — không truyền kwarg lạ."""
        called: list[tuple] = []

        def fake_view(channel, *args, **kwargs):
            called.append((channel, args, kwargs))
            return object()

        view = gamehub.GameHubView("main")
        with patch.object(gamehub, "_make_taixiu_view", fake_view):
            _run(view._open_taixiu(_FakeInteraction(user_id=999)))
        self.assertEqual(len(called), 1, "phải mở đúng 1 lần")
        _ch, args, kwargs = called[0]
        self.assertEqual(args, ())
        self.assertEqual(kwargs, {})

    def test_open_minigame_khong_no(self):
        view = gamehub.GameHubView("main")
        with patch.object(gamehub, "_launch_panel", new=_async_none()):
            _run(view._open_minigame(_FakeInteraction(user_id=1001), "baucua"))

    def test_send_help_khong_no(self):
        view = gamehub.GameHubView("main")
        _run(view._send_help(_FakeInteraction(user_id=1002)))


def _async_none():
    async def _inner(*args, **kwargs):
        return None

    return _inner


class TestEphemeralBehaviour(unittest.TestCase):
    def test_command_result_is_ephemeral_and_keeps_panel(self):
        import core.hub_commands as hub_commands

        interaction = _FakeInteraction()

        async def fake_economy(message, content, low_cmd):
            await message.channel.send("💰 Số dư: **1.000**")
            return True

        with patch.object(hub_commands, "handle_economy_command", fake_economy):
            ok = _run(hub_commands.run_prefix_command(interaction, "svi", scope=hub_commands.SCOPE_GAME))

        self.assertTrue(ok)
        self.assertEqual(interaction.response.deferred[0]["ephemeral"], True)
        self.assertEqual(len(interaction.response.edits), 0, "không đè bảng chính")
        self.assertEqual(len(interaction.channel.sent), 0, "không đăng công khai")
        self.assertEqual(len(interaction.followup.sent), 1)
        content, kwargs = interaction.followup.sent[0]
        self.assertIn("Số dư", content)
        self.assertEqual(kwargs.get("ephemeral"), True)

    def test_unknown_command_replies_ephemeral(self):
        import core.hub_commands as hub_commands

        interaction = _FakeInteraction()

        async def fake_economy(message, content, low_cmd):
            return False

        with patch.object(hub_commands, "handle_economy_command", fake_economy):
            ok = _run(hub_commands.run_prefix_command(interaction, "skhongtontai", scope=hub_commands.SCOPE_GAME))
        self.assertFalse(ok)
        self.assertEqual(len(interaction.followup.sent), 1)
        self.assertEqual(interaction.followup.sent[0][1].get("ephemeral"), True)

    def test_sanxin_is_public_with_auto_delete(self):
        import core.hub_commands as hub_commands

        interaction = _FakeInteraction()

        async def fake_economy(message, content, low_cmd):
            await message.channel.send("🥣 **Ai đó** đang xin Ngân phiếu!", view=object())
            return True

        with patch.object(hub_commands, "handle_economy_command", fake_economy):
            ok = _run(hub_commands.run_public_sanxin(interaction))

        self.assertTrue(ok)
        self.assertEqual(len(interaction.channel.sent), 1, "phải đăng công khai")
        _content, kwargs = interaction.channel.sent[0]
        self.assertEqual(kwargs.get("delete_after"), PUBLIC_DELETE_AFTER)
        self.assertEqual(PUBLIC_DELETE_AFTER, 900)
        self.assertEqual(len(interaction.followup.sent), 1, "kèm xác nhận ephemeral")
        self.assertEqual(interaction.followup.sent[0][1].get("ephemeral"), True)

    def test_panel_button_replies_ephemeral_without_overwriting_panel(self):
        interaction = _FakeInteraction()
        interaction.message = SimpleNamespace(flags=SimpleNamespace(ephemeral=False))
        view = gamehub.GameHubView("main")
        _run(view._open_kind(interaction, "daily"))
        self.assertEqual(len(interaction.response.edits), 0, "không được ghi đè bảng đã ghim")
        self.assertEqual(len(interaction.response.sent), 1)
        _content, kwargs = interaction.response.sent[0]
        self.assertEqual(kwargs.get("ephemeral"), True)
        self.assertIn("embed", kwargs)
        self.assertIn("view", kwargs)

    def test_ephemeral_button_edits_in_place(self):
        interaction = _FakeInteraction()
        interaction.message = SimpleNamespace(flags=SimpleNamespace(ephemeral=True))
        view = gamehub.GameHubView("daily")
        _run(view._open_kind(interaction, "main"))
        self.assertEqual(len(interaction.response.edits), 1, "bảng con phải sửa tại chỗ")
        self.assertEqual(len(interaction.response.sent), 0)
        _content, kwargs = interaction.response.edits[0]
        self.assertIn("embed", kwargs)
        self.assertIn("view", kwargs)

    def test_lookup_map_button_replies_ephemeral_from_public_panel(self):
        interaction = _FakeInteraction()
        interaction.message = SimpleNamespace(flags=SimpleNamespace(ephemeral=False))
        _run(lookuphub.LookupHubView("main")._show(interaction, "maps", "ky_ngo", 0))
        self.assertEqual(len(interaction.response.edits), 0)
        self.assertEqual(len(interaction.response.sent), 1)
        self.assertEqual(interaction.response.sent[0][1].get("ephemeral"), True)

    def test_room_id_isolated_per_user_and_channel(self):
        from shared.interaction_shim import EphemeralChannel

        channel = _FakeChannel(777)
        a = _FakeInteraction(user_id=1, channel=channel)
        b = _FakeInteraction(user_id=2, channel=channel)
        self.assertNotEqual(EphemeralChannel(a).id, EphemeralChannel(b).id)
        self.assertEqual(EphemeralChannel(a).id, EphemeralChannel(_FakeInteraction(user_id=1, channel=channel)).id)
        self.assertEqual(EphemeralChannel(a).public_channel.id, 777)


# ==============================================================================
# 5. JACKPOT CÔNG KHAI
# ==============================================================================
class TestBigWinAnnounce(unittest.TestCase):
    def test_announce_only_above_threshold(self):
        from shared.win_announce import announce_big_win, is_big_win

        lines = ["• 🏆 **A** thắng **+120,000 Ngân phiếu**"]
        self.assertTrue(is_big_win(lines))
        self.assertFalse(is_big_win(["• ❌ **A** thua **-500 Ngân phiếu**"]))

        channel = _FakeChannel(777)
        self.assertTrue(_run(announce_big_win(channel, lines, game_label="Tài Xỉu", round_id="TX1")))
        self.assertEqual(len(channel.sent), 1)
        content, kwargs = channel.sent[0]
        self.assertIn("JACKPOT", content)
        self.assertEqual(kwargs.get("delete_after"), PUBLIC_DELETE_AFTER)

    def test_small_win_does_not_announce(self):
        from shared.win_announce import announce_big_win

        channel = _FakeChannel(777)
        self.assertFalse(
            _run(announce_big_win(channel, ["• 🏆 **A** thắng **+900 Ngân phiếu**"], game_label="Bầu Cua"))
        )
        self.assertEqual(len(channel.sent), 0)


# ==============================================================================
# 6. SLASH COMMAND ĐĂNG BẢNG
# ==============================================================================
class TestSetupSlashCommands(unittest.TestCase):
    def test_setup_panel_commands_registered(self):
        class _CmdStub:
            def autocomplete(self, _name):
                def deco(fn):
                    return fn

                return deco

        class _Tree:
            def __init__(self):
                self.commands = {}

            def command(self, **kwargs):
                def deco(fn):
                    self.commands[kwargs.get("name")] = fn
                    return _CmdStub()

                return deco

        tree = _Tree()
        cmd_mod.register_slash_commands(tree)
        self.assertIn("setup_admin_panel", tree.commands)
        self.assertIn("setup_game_panel", tree.commands)
        self.assertIn("setup_lookup_panel", tree.commands)


if __name__ == "__main__":
    unittest.main()
