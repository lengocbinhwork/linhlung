"""Test cho 2 bảng Persistent View: **Giải Trí Đường** và **Tra Cứu**.

Bản refactor chuyển từ hệ nút sang **4 menu chọn** mỗi bảng, theo đúng khuôn
``core/admin_panel.py``. Các nhóm kiểm tra:

1. Đúng 4 ``discord.ui.Select``/bảng, ``timeout=None``, ``custom_id`` cố định,
   duy nhất, ≤ 25 option/menu, ≤ 5 hàng/message.
2. Không mất lệnh cũ: mọi lệnh từng có trên bảng nút đều còn trong menu; 3 mục
   kinh tế đã chuyển từ Tra Cứu sang Giải Trí.
3. Modal chỉ chứa ``TextInput`` (Discord từ chối Select trong Modal — lỗi 50035).
4. Embed/View phân trang được dựng trên event loop chính, không trong ``to_thread``.
5. ``format_hits_lines`` không rò ``| Bí danh:``; shim không chèn
   ``✅ Đã thực hiện.`` khi đã có embed.
6. Đăng/ghim bảng, fallback kênh Tra Cứu, đăng ký Persistent View sau restart.
"""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import discord

import core.commands as cmd_mod
import core.game_hub_panel as gamehub
import core.lookup_hub_panel as lookuphub
import core.lookup_service as lookup_service
import shared.interaction_shim as shim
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


def _async_none():
    async def _inner(*args, **kwargs):
        return None

    return _inner


# ==============================================================================
# 1. 4 MENU CHỌN / PERSISTENT VIEW
# ==============================================================================
class TestPersistentSelects(unittest.TestCase):
    def _assert_view(self, view, *, prefix: str):
        self.assertIsNone(view.timeout, "bảng chính phải Persistent (timeout=None)")
        self.assertEqual(len(view.children), 4, "mỗi bảng đúng 4 menu chọn")
        rows = set()
        ids = []
        for child in view.children:
            self.assertIsInstance(child, discord.ui.Select)
            self.assertEqual((child.min_values, child.max_values), (1, 1))
            self.assertLessEqual(len(child.options), 25, "Discord giới hạn 25 option/menu")
            self.assertGreaterEqual(len(child.options), 1)
            self.assertLessEqual(child.row, 4, "Discord giới hạn 5 hàng (row 0..4)")
            rows.add(child.row)
            ids.append(child.custom_id)
            self.assertTrue(str(child.custom_id).startswith(prefix), child.custom_id)
            self.assertLessEqual(len(str(child.custom_id)), 100)
            self.assertTrue(str(child.placeholder or "").strip())
            values = []
            for opt in child.options:
                self.assertTrue(str(opt.label or "").strip())
                self.assertLessEqual(len(str(opt.label)), 100)
                self.assertLessEqual(len(str(opt.description or "")), 100)
                self.assertTrue(str(opt.value or "").strip())
                values.append(opt.value)
            self.assertEqual(len(values), len(set(values)), f"{child.custom_id}: value trùng")
        self.assertEqual(len(ids), len(set(ids)), "custom_id giữa 4 menu phải duy nhất")
        self.assertEqual(rows, {0, 1, 2, 3}, "4 menu nằm ở 4 hàng riêng")

    def test_game_hub_has_exactly_four_persistent_selects(self):
        view = gamehub.GameHubView("main")
        self._assert_view(view, prefix=gamehub.GAMEHUB_ID_PREFIX)
        self.assertEqual(
            [c.custom_id for c in view.children],
            [gamehub.SEL_DAILY_ID, gamehub.SEL_WORK_ID, gamehub.SEL_ECONOMY_ID, gamehub.SEL_MINI_ID],
        )
        self.assertEqual(
            [c.placeholder for c in view.children],
            [
                "📅 Hằng ngày, Hồ sơ & BXH — chọn lệnh…",
                "🎣 Lao động & Việc làm — chọn lệnh…",
                "🏦 Cửa hàng, Ngân hàng & Cổ phiếu — chọn lệnh…",
                "🎲 Minigame & Trợ giúp — chọn trò chơi…",
            ],
        )

    def test_lookup_hub_has_exactly_four_persistent_selects(self):
        view = lookuphub.LookupHubView("main")
        self._assert_view(view, prefix=lookuphub.LOOKUP_ID_PREFIX)
        self.assertEqual(
            [c.custom_id for c in view.children],
            [lookuphub.SEL_GAME_ID, lookuphub.SEL_PROFILE_ID, lookuphub.SEL_AI_ID, lookuphub.SEL_HELP_ID],
        )
        self.assertEqual(
            [c.placeholder for c in view.children],
            [
                "🧭 Tra cứu Nghịch Thủy Hàn — chọn chủ đề…",
                "🪪 Hồ sơ, Vai trò & Sự kiện — chọn mục…",
                "🤖 Hỏi AI & Tìm nhanh — chọn nhân vật/công cụ…",
                "📖 Trợ giúp & Danh sách lệnh — chọn mục…",
            ],
        )

    def test_eight_custom_ids_are_globally_unique(self):
        ids = [c.custom_id for c in gamehub.GameHubView("main").children]
        ids += [c.custom_id for c in lookuphub.LookupHubView("main").children]
        self.assertEqual(len(ids), 8)
        self.assertEqual(len(ids), len(set(ids)))

    def test_lookup_embed_no_longer_advertises_moved_economy_features(self):
        embed = lookuphub.build_main_embed()
        desc = (embed.description or "").lower()
        for token in ("/chungkhoan", "/vieclam", "bxh xu", "cổ phiếu"):
            self.assertNotIn(token, desc)

    def test_game_embed_advertises_moved_economy_features(self):
        embed = gamehub.build_hub_embed("main")
        desc = (embed.description or "").lower()
        for token in ("bxh xu", "cổ phiếu", "việc làm"):
            self.assertIn(token, desc)

    def test_submenu_ephemeral_view_still_has_a_timeout(self):
        # Bảng chính timeout=None; bảng con ephemeral phải tự hết hạn để không rò ViewStore.
        self.assertIsNotNone(gamehub.GameHubView("main", ephemeral=True).timeout)
        self.assertIsNotNone(lookuphub.LookupHubView("main", ephemeral=True).timeout)


# ==============================================================================
# 2. KHÔNG MẤT LỆNH / CHUYỂN 3 MỤC KINH TẾ
# ==============================================================================
class TestCommandCoverage(unittest.TestCase):
    OLD_GAME_COMMANDS = {
        # MAIN + DAILY
        "sdiemdanh", "svi", "snv", "stui", "sstreak", "sticket", "sls", "spc", "scap",
        "stanthu", "sanxin", "sbxhxu", "sbxhfish",
        # WORK
        "scauca", "sdaomo", "ssanthu", "schatcay", "sluyenkim", "scd", "sbosuutam",
        "stkcauca", "sbanca", "sbanmo", "sbanthu", "sbango",
        # ECONOMY
        "scuahang", "snganhang", "smotk",
    }

    def test_game_hub_keeps_all_old_prefix_commands(self):
        commands = {
            spec.command
            for specs in gamehub.OPTIONS_BY_ID.values()
            for spec in specs
            if spec.command
        }
        self.assertTrue(self.OLD_GAME_COMMANDS <= commands, self.OLD_GAME_COMMANDS - commands)

    def test_game_hub_has_moved_economy_entries(self):
        keys = {spec.key for specs in gamehub.OPTIONS_BY_ID.values() for spec in specs}
        for key in ("sbxhxu", "modal:chungkhoan", "job:home", "job:hub"):
            self.assertIn(key, keys)

    def test_lookup_hub_has_no_economy_entries(self):
        forbidden = ("bxhxu", "cophieu", "chungkhoan", "vieclam")
        for specs in lookuphub.OPTIONS_BY_ID.values():
            for spec in specs:
                blob = f"{spec.key} {spec.command} {spec.action}".lower()
                for token in forbidden:
                    self.assertNotIn(token, blob, f"Tra Cứu còn mục kinh tế: {spec}")

    def test_lookup_hub_has_all_lookup_entries(self):
        keys = {spec.key for specs in lookuphub.OPTIONS_BY_ID.values() for spec in specs}
        expected = {
            "ky_ngo", "nhan_gian", "thanh_tuu", "tham_hiem", "cot_truyen", "dau_chan",
            "phong_vat", "nghe_nghiep", "tim_khoa", "skienthuc",
            "svaitro", "shoso", "sbxhchat", "su_kien", "bang_quynh",
            "ai_main", "ai_char2", "ai_char1", "tim_thu",
            "help_all", "help_lookup", "help_prefix", "help_slash",
        }
        self.assertEqual(keys, expected)

    def test_prefix_commands_have_no_underscore(self):
        for module in (gamehub, lookuphub):
            specs = [s for group in module.OPTIONS_BY_ID.values() for s in group]
            for spec in specs:
                if spec.command:
                    self.assertNotIn("_", spec.command, spec.command)

    def test_no_admin_action_in_either_hub(self):
        for module in (gamehub, lookuphub):
            specs = [s for group in module.OPTIONS_BY_ID.values() for s in group]
            for spec in specs:
                for prefix in module.ADMIN_COMMAND_PREFIXES:
                    self.assertFalse(spec.command.startswith(prefix), f"{module.__name__}: {spec.command}")


class TestActionCoverage(unittest.TestCase):
    def test_every_game_action_is_handled(self):
        allowed = {"back", "cmd", "help", "job:home", "job:hub", "public:sanxin", "quickbet"}
        prefixes = ("minigame:", "modal:")
        for specs in gamehub.OPTIONS_BY_ID.values():
            for spec in specs:
                self.assertTrue(
                    spec.action in allowed or spec.action in gamehub.MODALS or spec.action.startswith(prefixes),
                    f"{spec.key}: hành động chưa xử lý ({spec.action})",
                )
                if spec.action == "cmd":
                    self.assertTrue(spec.command, f"{spec.key}: thiếu câu lệnh")

    def test_every_lookup_action_is_handled(self):
        allowed = {"grid", "topic", "event", "bxh:chat", "bang_quynh", "cmd"}
        prefixes = ("help:", "modal:")
        for specs in lookuphub.OPTIONS_BY_ID.values():
            for spec in specs:
                self.assertTrue(
                    spec.action in allowed or spec.action.startswith(prefixes),
                    f"{spec.key}: hành động chưa xử lý ({spec.action})",
                )
                if spec.action == "cmd":
                    self.assertTrue(spec.command, f"{spec.key}: thiếu câu lệnh")


# ==============================================================================
# 3. MODAL — CHỈ TEXTINPUT
# ==============================================================================
class TestModals(unittest.TestCase):
    def test_every_game_modal_uses_text_input_only(self):
        for action, factory in gamehub.MODALS.items():
            modal = factory()
            self.assertLessEqual(len(modal.title or ""), 45, f"{action}: tiêu đề quá dài")
            self.assertTrue(1 <= len(modal.children) <= 5, f"{action}: sai số thành phần")
            for child in modal.children:
                self.assertNotIsInstance(child, discord.ui.Select, f"{action}: Select trong Modal → lỗi 50035")
                self.assertIsInstance(child, discord.ui.TextInput, f"{action}: chỉ được dùng TextInput")
                self.assertLessEqual(len(str(child._underlying.label or "")), 45, f"{action}: nhãn quá dài")
                self.assertTrue(str(child.custom_id or ""), f"{action}: thiếu custom_id")
                self.assertLessEqual(len(str(child.custom_id)), 100)

    def test_lookup_modals_use_text_input_only(self):
        modals = [
            lookuphub.AIQuestionModal("char_1"),
            lookuphub.AIQuestionModal(""),
            lookuphub.KeywordModal(),
            lookuphub.TimThuModal(),
        ]
        for modal in modals:
            for child in modal.children:
                self.assertNotIsInstance(child, discord.ui.Select)
                self.assertIsInstance(child, discord.ui.TextInput)
        # Khi mở từ menu AI, không cần ô nhập nhân vật; mở tự do thì có ô tùy chọn.
        self.assertEqual(len(lookuphub.AIQuestionModal("char_2").children), 1)
        self.assertEqual(len(lookuphub.AIQuestionModal("").children), 2)

    def test_coin_flip_modal_has_human_readable_placeholder(self):
        modal = gamehub.CoinFlipModal()
        self.assertEqual(modal.pick_input.placeholder, "Ngửa hoặc Sấp")
        self.assertEqual(len(modal.children), 2)

    def test_coin_side_parser_accepts_accent_case_and_aliases(self):
        for raw in ("Ngửa", "ngua", "NGỬA", "mặt ngửa", "heads", "H"):
            self.assertEqual(gamehub.parse_coin_side(raw), "ngua", raw)
        for raw in ("Sấp", "sap", "SẤP", "mặt sấp", "tails", "T"):
            self.assertEqual(gamehub.parse_coin_side(raw), "sap", raw)
        for raw in ("", "  ", "búa", "kéo"):
            self.assertEqual(gamehub.parse_coin_side(raw), "")

    def test_modal_sources_do_not_contain_select(self):
        for rel, start, end in (
            ("core/game_hub_panel.py", "class _HubModal", "class GameHubView"),
            ("core/lookup_hub_panel.py", "class AIQuestionModal", "class LookupHubView"),
        ):
            src = (ROOT / rel).read_text(encoding="utf-8")
            block = src[src.index(start):src.index(end)]
            self.assertNotIn("discord.ui.Select", block, f"{rel}: Select nằm trong vùng Modal")

    def test_modal_factories_generate_unique_ids(self):
        a = gamehub.MODALS["modal:mua"]()
        b = gamehub.MODALS["modal:mua"]()
        self.assertTrue(a.custom_id and b.custom_id)
        self.assertNotEqual(a.custom_id, b.custom_id)
        self.assertLessEqual(len(a.custom_id), 100)


# ==============================================================================
# 4. PHÂN TRANG TRÊN EVENT LOOP CHÍNH
# ==============================================================================
class _ViewSpy:
    instances = []
    loop_ok = False

    def __init__(self, pages, title, author_id=0, timeout=180.0):
        self.pages = pages
        self.title = title
        self.author_id = int(author_id)
        self.timeout = timeout
        try:
            asyncio.get_running_loop()
            self.loop_ok = True
        except RuntimeError:
            self.loop_ok = False
        _ViewSpy.loop_ok = self.loop_ok
        _ViewSpy.instances.append(self)

    def is_finished(self):
        return False

    def is_dispatchable(self):
        return True

    def build_embed(self):
        return SimpleNamespace(title=self.title, description=self.pages[0])


def _hits(n=20):
    return [
        {
            "rank": idx,
            "source": "knowledge",
            "title": f"Thành tựu mẫu {idx}",
            "content": f"Thành tựu mẫu {idx} — nội dung đủ dài để tạo nhiều trang {idx}",
        }
        for idx in range(n)
    ]


class TestPaginationOnMainLoop(unittest.TestCase):
    def setUp(self):
        _ViewSpy.instances = []

    def test_map_detail_builds_view_on_main_loop(self):
        interaction = _FakeInteraction()
        with patch.object(lookuphub, "search_category_fts", return_value=_hits(20)), patch.object(
            cmd_mod, "KnowledgePaginationView", _ViewSpy
        ):
            _run(lookuphub._reply_map(interaction, "ky_ngo", "Bạch Đế Thành"))
        self.assertEqual(len(_ViewSpy.instances), 1)
        self.assertTrue(_ViewSpy.instances[0].loop_ok, "View bị tạo trong thread → interaction timeout")
        self.assertEqual(len(interaction.response.edits), 0)
        self.assertEqual(len(interaction.channel.sent), 0)
        self.assertEqual(len(interaction.followup.sent), 1)
        _content, kwargs = interaction.followup.sent[0]
        self.assertEqual(kwargs.get("view"), _ViewSpy.instances[0])
        self.assertIn("embed", kwargs)

    def test_topic_builds_view_on_main_loop(self):
        interaction = _FakeInteraction()
        lines = [f"• Thành tựu {i}: mô tả" for i in range(20)]
        with patch.object(lookuphub, "collect_keyword_lines", return_value=lines), patch.object(
            cmd_mod, "KnowledgePaginationView", _ViewSpy
        ):
            _run(lookuphub._reply_topic(interaction, "thanh_tuu"))
        self.assertEqual(len(_ViewSpy.instances), 1)
        self.assertTrue(_ViewSpy.instances[0].loop_ok)
        self.assertEqual(len(interaction.followup.sent), 1)

    def test_source_never_builds_view_inside_to_thread(self):
        for rel in ("core/lookup_hub_panel.py", "core/game_hub_panel.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("to_thread(build_fts_embed", src)
            self.assertNotIn("to_thread(build_keyword_result_embed", src)
            self.assertNotIn("to_thread(build_lines_embed", src)


# ==============================================================================
# 5. TÌM KIẾM / BÍ DANH / SHIM
# ==============================================================================
class TestKeywordAndAlias(unittest.TestCase):
    def test_format_hits_lines_strips_alias_tail(self):
        lines = lookup_service.format_hits_lines(
            [{"rank": 1, "source": "knowledge", "title": "Bạch Đế", "content": "Nội dung chính | Bí danh: Bạch Đế Thành"}]
        )
        self.assertEqual(len(lines), 1)
        self.assertIn("Nội dung chính", lines[0])
        self.assertNotIn("Bí danh", lines[0])

    def test_phrase_matching_is_accent_insensitive_and_word_bounded(self):
        self.assertTrue(lookup_service.contains_phrase("Thành Tựu Mới", "thanh tuu"))
        self.assertTrue(lookup_service.contains_phrase("thanh tuu", "THÀNH TỰU"))
        self.assertFalse(lookup_service.contains_phrase("Thành TựuXYZ", "thanh tuu"))
        self.assertFalse(lookup_service.contains_phrase("xyz", "thanh tuu"))

    def test_collect_keyword_lines_filters_fts_noise(self):
        raw = [
            {"rank": 1, "source": "knowledge", "title": "Thành Tựu A", "content": "Mốc 1"},
            {"rank": 2, "source": "knowledge", "title": "Thành TựuXYZ", "content": "Nhiễu"},
            {"rank": 3, "source": "knowledge", "title": "Khác", "content": "Không liên quan"},
        ]
        with patch.object(lookup_service, "search_category_fts", return_value=raw):
            lines = lookup_service.collect_keyword_lines("thanh tuu")
        self.assertTrue(any("Thành Tựu A" in line for line in lines))
        self.assertFalse(any("XYZ" in line or "Khác" in line for line in lines))

    def test_keyword_embed_paginates_and_keeps_owner(self):
        lines = [f"• Mục {i}" for i in range(20)]
        embed, view = lookup_service.build_keyword_result_embed("mục", owner_id=456, lines=lines)
        self.assertIsNotNone(embed)
        self.assertIsNotNone(view)
        self.assertEqual(view.author_id, 456)
        self.assertGreaterEqual(len(view.pages), 2)


class TestShimDoesNotAddFallbackWithPayload(unittest.TestCase):
    def test_reply_with_embed_has_empty_content(self):
        interaction = _FakeInteraction()
        self.assertTrue(_run(shim.reply_ephemeral(interaction, embed=object())))
        content, kwargs = interaction.response.sent[0]
        self.assertEqual(content, "")
        self.assertIn("embed", kwargs)
        self.assertNotIn(shim.FALLBACK_TEXT, content)

    def test_reply_with_view_has_empty_content(self):
        interaction = _FakeInteraction()
        self.assertTrue(_run(shim.reply_ephemeral(interaction, view=object())))
        self.assertEqual(interaction.response.sent[0][0], "")

    def test_public_show_with_embed_has_empty_content(self):
        interaction = _FakeInteraction()
        interaction.message = SimpleNamespace(flags=SimpleNamespace(ephemeral=False))
        self.assertTrue(_run(shim.show_ephemeral(interaction, embed=object())))
        content, kwargs = interaction.response.sent[0]
        self.assertEqual(content, "")
        self.assertIn("embed", kwargs)

    def test_edit_with_embed_has_empty_content(self):
        interaction = _FakeInteraction()
        self.assertTrue(_run(shim.edit_ephemeral(interaction, embed=object())))
        self.assertEqual(interaction.edits[0]["content"], "")

    def test_no_payload_still_uses_fallback(self):
        interaction = _FakeInteraction()
        self.assertTrue(_run(shim.reply_ephemeral(interaction)))
        self.assertEqual(interaction.response.sent[0][0], shim.FALLBACK_TEXT)


# ==============================================================================
# 6. LƯỚI BẢN ĐỒ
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

    def test_map_view_respects_discord_limits(self):
        view = lookuphub.MapGridView("ky_ngo", 0, [f"M{i}" for i in range(45)])
        self.assertLessEqual(len(view.children), 25)
        rows = {}
        for child in view.children:
            self.assertLessEqual(child.row, 4)
            rows[child.row] = rows.get(child.row, 0) + 1
        for row, count in rows.items():
            self.assertLessEqual(count, 5, f"hàng {row} có {count} nút (>5)")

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
        text = lookup_service.build_map_detail_text("ky_ngo", "ZzzKhongTonTaiXyz999")
        self.assertIn("Chưa có dữ liệu", text)


# ==============================================================================
# 7. ĐƯỜNG CHẠY THẬT / EPHEMERAL
# ==============================================================================
class TestGameHubRuntimePaths(unittest.TestCase):
    def test_open_taixiu_goi_view_khong_tham_so_la(self):
        called = []

        def fake_view(channel, *args, **kwargs):
            called.append((channel, args, kwargs))
            return object()

        view = gamehub.GameHubView("main")
        with patch.object(gamehub, "_make_taixiu_view", fake_view):
            _run(view._open_taixiu(_FakeInteraction(user_id=999)))
        self.assertEqual(len(called), 1)
        _ch, args, kwargs = called[0]
        self.assertEqual(args, ())
        self.assertEqual(kwargs, {})

    def test_open_minigame_does_not_raise(self):
        view = gamehub.GameHubView("main")
        with patch.object(gamehub, "_launch_panel", new=_async_none()):
            _run(view._open_minigame(_FakeInteraction(user_id=1001), "baucua"))

    def test_send_help_sends_embed(self):
        interaction = _FakeInteraction()
        _run(gamehub.GameHubView("main")._send_help(interaction))
        self.assertEqual(len(interaction.response.sent), 1)
        self.assertIn("embed", interaction.response.sent[0][1])

    def test_game_select_action_stays_ephemeral(self):
        interaction = _FakeInteraction()
        interaction.message = SimpleNamespace(flags=SimpleNamespace(ephemeral=False))
        spec = next(s for s in gamehub.DAILY_OPTIONS if s.action == "cmd")
        with patch.object(gamehub, "run_prefix_command", new=_async_none()):
            _run(gamehub.GameHubView("main").handle_action(interaction, spec))
        self.assertEqual(len(interaction.response.edits), 0)
        self.assertEqual(len(interaction.channel.sent), 0)

    def test_lookup_grid_from_public_panel_replies_ephemeral(self):
        interaction = _FakeInteraction()
        interaction.message = SimpleNamespace(flags=SimpleNamespace(ephemeral=False))
        spec = next(s for s in lookuphub.GAME_OPTIONS if s.action == "grid")
        with patch.object(lookuphub, "list_map_names", return_value=["Bạch Đế Thành"]):
            _run(lookuphub.LookupHubView("main").handle_action(interaction, spec))
        self.assertEqual(len(interaction.response.edits), 0)
        self.assertEqual(len(interaction.response.sent), 1)
        self.assertEqual(interaction.response.sent[0][1].get("ephemeral"), True)

    def test_lookup_modal_action_opens_modal(self):
        interaction = _FakeInteraction()
        spec = next(s for s in lookuphub.AI_OPTIONS if s.key == "ai_char2")
        _run(lookuphub.LookupHubView("main").handle_action(interaction, spec))
        self.assertEqual(len(interaction.response.modals), 1)
        modal = interaction.response.modals[0]
        self.assertEqual(modal.character_key, "char_2")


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

    def test_room_id_isolated_per_user_and_channel(self):
        from shared.interaction_shim import EphemeralChannel

        channel = _FakeChannel(777)
        a = _FakeInteraction(user_id=1, channel=channel)
        b = _FakeInteraction(user_id=2, channel=channel)
        self.assertNotEqual(EphemeralChannel(a).id, EphemeralChannel(b).id)
        self.assertEqual(EphemeralChannel(a).id, EphemeralChannel(_FakeInteraction(user_id=1, channel=channel)).id)
        self.assertEqual(EphemeralChannel(a).public_channel.id, 777)


# ==============================================================================
# 8. JACKPOT CÔNG KHAI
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
# 9. ĐĂNG / GHIM / ĐĂNG KÝ VIEW
# ==============================================================================
class TestPublishing(unittest.TestCase):
    def test_publish_game_panel_sends_pins_and_saves(self):
        bot = _FakeBot(_FakeChannel(777))
        with patch.object(gamehub, "GOSSIP_CHANNEL_ID", 777), patch.object(
            gamehub, "load_game_hub_state", return_value={}
        ), patch.object(gamehub, "save_game_hub_state", return_value=True) as saver:
            result = _run(gamehub.publish_game_panel(bot))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["action"], "sent")
        self.assertTrue(result["pinned"])
        self.assertEqual(len(bot._channel.sent), 1)
        _content, kwargs = bot._channel.sent[0]
        self.assertIsNone(kwargs["view"].timeout)
        self.assertEqual(len(kwargs["view"].children), 4)
        saver.assert_called_once()

    def test_publish_game_panel_edits_existing_message(self):
        existing = _FakeMessage()
        bot = _FakeBot(_FakeChannel(777, existing=existing))
        with patch.object(gamehub, "GOSSIP_CHANNEL_ID", 777), patch.object(
            gamehub, "load_game_hub_state", return_value={"channel_id": 777, "message_id": existing.id}
        ), patch.object(gamehub, "save_game_hub_state", return_value=True):
            result = _run(gamehub.publish_game_panel(bot))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["action"], "edited")
        self.assertEqual(len(existing.edits), 1)
        self.assertEqual(len(bot._channel.sent), 0, "không spam tin mới")
        existing.edits[0]["view"].stop()

    def test_lookup_falls_back_to_current_channel(self):
        bot = _FakeBot(_FakeChannel(555))
        with patch.object(lookuphub, "LOOKUP_CHANNEL_ID", 0), patch.object(
            lookuphub, "load_lookup_hub_state", return_value={}
        ), patch.object(lookuphub, "save_lookup_hub_state", return_value=True):
            result = _run(lookuphub.publish_lookup_panel(bot, fallback_channel_id=555))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["channel_id"], 555)
        self.assertEqual(len(bot._channel.sent), 1)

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
            self.assertEqual(len(view.children), 4)

    def test_ensure_lookup_skips_when_not_configured(self):
        bot = _FakeBot()
        with patch.object(lookuphub, "LOOKUP_CHANNEL_ID", 0):
            result = _run(lookuphub.ensure_lookup_hub_panel(bot))
        self.assertFalse(result["ok"])
        self.assertTrue(result.get("skipped"))
        self.assertEqual(len(bot._channel.sent), 0)


# ==============================================================================
# 10. SLASH COMMAND ĐĂNG BẢNG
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
