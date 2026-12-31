"""Hồi quy V8: chặn lỗi lặp "khu vực", lặp mở đầu, lặp câu và nối kho tra cứu auto-chat."""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import core.config as core_config
import services.db_core as db_core
from core import ai_engine, memory_engine
from services import schedulers
from services.utils import dedupe_repeated_phrase, strip_repetitive_openers


class TestCoordinateAndPhraseCleanup(unittest.TestCase):
    def test_sanitize_khong_sinh_khu_vuc_lap(self):
        out = ai_engine.sanitize_hallucinated_coordinates(
            "Mị Tỷ ở khu vực (123, 456) nhé",
            knowledge_context="",
        )
        self.assertNotIn("khu vực khu vực", out)
        self.assertNotIn("khu vực lân cận của khu vực lân cận", out)

    def test_sanitize_giu_toa_do_co_that(self):
        out = ai_engine.sanitize_hallucinated_coordinates(
            "Mốc cần tới là (905, 593) nhé",
            knowledge_context="Bản đồ Biện Kinh có mốc (905, 593)",
        )
        self.assertIn("(905, 593)", out)

    def test_tidy_coordinate_gap_xoa_gioi_tu_treo_truoc_de(self):
        out = ai_engine._tidy_coordinate_gap(
            "ghé qua điểm Tim Hoa Ở Đào Khê tại để xem cảnh sắc"
        )
        self.assertEqual(out, "ghé qua điểm Tim Hoa Ở Đào Khê để xem cảnh sắc")

    def test_tidy_coordinate_gap_xoa_gioi_tu_treo_va_dau_cau_lap(self):
        cases = {
            "ghé ngay tại để xem cảnh": "ghé để xem cảnh",
            "dừng tại điểm , rồi đi tiếp": "dừng, rồi đi tiếp",
            "cùng tới đó ở nhé!!": "cùng tới đó nhé!",
            "vòng qua góc tại.": "vòng qua góc.",
            "ghé chỗ cũ tại": "ghé chỗ cũ",
        }
        for raw, expected in cases.items():
            self.assertEqual(ai_engine._tidy_coordinate_gap(raw), expected, msg=raw)

    def test_dedupe_repeated_phrase(self):
        self.assertEqual(dedupe_repeated_phrase("khu vực khu vực lân cận"), "khu vực lân cận")
        self.assertEqual(
            dedupe_repeated_phrase("khu vực lân cận của khu vực lân cận"),
            "khu vực lân cận",
        )


class TestPickTopicWindow(unittest.TestCase):
    def setUp(self):
        memory_engine._RECENT_TOPICS.clear()
        self.addCleanup(memory_engine._RECENT_TOPICS.clear)

    def test_pick_topic_tranh_lap_trong_8_muc_gan_nhat(self):
        topics = [f"Chủ đề {i}" for i in range(18)]
        with patch.object(memory_engine, "get_characters_config", return_value={"TOPICS": topics}):
            picked = [memory_engine.pick_topic() for _ in range(40)]
        for i, topic in enumerate(picked):
            recent_8 = picked[max(0, i - 8):i]
            self.assertNotIn(topic, recent_8, msg=f"lượt {i} lặp trong 8 mục gần nhất: {topic}")
        self.assertEqual(len(memory_engine._RECENT_TOPICS), 20)


class TestOpenerAndSimilarity(unittest.TestCase):
    def test_strip_opener_khong_khop_chuoi_con(self):
        text = "Hừ, chuyện nhỏ thôi."
        out = strip_repetitive_openers(text, "Bạn ấy hững hờ quá.")
        self.assertEqual(out, text)

    def test_is_too_similar_to_recent(self):
        recent = ["Jessica rất vui vì hôm nay trời đẹp và cả đội đang rảnh"]
        self.assertTrue(
            ai_engine.is_too_similar_to_recent(
                "Jessica rất vui vì hôm nay trời đẹp và cả đội đang rảnh",
                recent,
            )
        )
        self.assertFalse(
            ai_engine.is_too_similar_to_recent(
                "Mị Tỷ nhắc mọi người nhớ uống nước trước giờ bang chiến",
                recent,
            )
        )

    def test_anti_repeat_block_cho_tung_nhan_vat(self):
        repeated = ai_engine._build_anti_repeat_block(
            "char_1", ["perfect style", "perfect idea"]
        )
        self.assertIn("[TRÁNH LẶP Ở LƯỢT NÀY]:", repeated)
        self.assertIn("perfect", repeated)
        self.assertIn("muội", repeated)
        self.assertIn("Jessica", repeated)

        gentle = ai_engine._build_anti_repeat_block("char_2", [])
        self.assertIn("tiếng Anh", gentle)
        self.assertIn("dịu dàng", gentle)

    def test_anti_repeat_block_bat_lap_cheo_2_nhan_vat(self):
        block = ai_engine._build_anti_repeat_block(
            "char_1",
            ["Mình vừa thử perfect style cho phó bản này"],
            peer_recent_messages=[
                "perfect style của cậu ổn đấy",
                "ôi dào đừng lo chuyện nhỏ",
                "ôi dào cứ thong thả thôi",
            ],
        )
        self.assertIn("[TRÁNH LẶP Ở LƯỢT NÀY]:", block)
        self.assertIn("perfect style", block)
        self.assertIn("perfect", block)
        self.assertIn("ôi dào", block)

    def test_is_too_similar_bat_cau_dao_trat_tu_bigram(self):
        recent = ["Hôm nay cả đội mình cùng đi đánh phó bản ở Biện Kinh nhé"]
        self.assertTrue(
            ai_engine.is_too_similar_to_recent(
                "Ở Biện Kinh nhé hôm nay cả đội mình cùng đi đánh phó bản",
                recent,
            )
        )
        self.assertGreater(ai_engine.max_similarity_to_recent("đi đánh phó bản hôm nay", recent), 0.0)

    def test_is_too_similar_chuan_hoa_dong_nghia(self):
        recent = ["Đi bc không"]
        self.assertTrue(ai_engine.is_too_similar_to_recent("Đi bang chiến không", recent))
        with patch.object(ai_engine, "_get_synonym_map", return_value={}):
            self.assertFalse(ai_engine.is_too_similar_to_recent("Đi bang chiến không", recent))

    def test_is_too_similar_bat_trung_mo_dau_6_tu(self):
        recent = ["Mình vừa mở hộp quà nhận được nhiều vật phẩm hiếm lắm"]
        candidate = "Mình vừa mở hộp quà nhận được toàn đồ rác thôi"
        # 6 từ mở đầu trùng khít nhưng nửa sau khác hẳn -> vẫn bị coi là lặp khuôn mở câu
        self.assertTrue(ai_engine.is_too_similar_to_recent(candidate, recent))
        self.assertFalse(ai_engine.is_too_similar_to_recent("Hôm nay trời mưa tầm tã quá", recent))


class TestCoherenceInjection(unittest.TestCase):
    def test_inject_coherence_prompt_khong_lap_note(self):
        once = ai_engine._inject_coherence_prompt("Nội dung thử")
        twice = ai_engine._inject_coherence_prompt(once)
        self.assertEqual(twice.count("Bộ lọc tự kiểm tra trước khi xuất lời thoại:"), 1)
        self.assertEqual(once, twice)


class TestAutochatLookup(unittest.TestCase):
    def setUp(self):
        schedulers._RECENT_AUTOCHAT_LOOKUPS.clear()
        self.addCleanup(schedulers._RECENT_AUTOCHAT_LOOKUPS.clear)

    def test_pick_random_lookup_snippet_that_va_khong_lap_lien_tiep(self):
        label1, snippet1 = schedulers._pick_random_lookup_snippet(max_lines=6)
        label2, snippet2 = schedulers._pick_random_lookup_snippet(max_lines=6)
        self.assertTrue(snippet1.strip())
        self.assertTrue(snippet2.strip())
        self.assertTrue(label1.strip())
        self.assertTrue(label2.strip())
        self.assertNotEqual(label1, label2)


class TestAutochatTopicPersistence(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.db_path = os.path.join(self.tmpdir.name, "topics.db")
        self._p_config = patch.object(core_config, "DB_PATH", self.db_path)
        self._p_db = patch.object(db_core, "DB_PATH", self.db_path)
        self._p_config.start()
        self._p_db.start()
        self.addCleanup(self._p_config.stop)
        self.addCleanup(self._p_db.stop)
        self.addCleanup(db_core.close_all_connections)
        schedulers.RECENT_AUTOCHAT_TOPICS.clear()
        self.addCleanup(schedulers.RECENT_AUTOCHAT_TOPICS.clear)
        db_core.init_db()

    def test_luu_va_doc_lai_qua_restart(self):
        with patch.object(schedulers, "pick_topic", return_value="Chủ đề A"):
            self.assertEqual(schedulers._pick_fresh_autochat_topic(7200), "Chủ đề A")
        with db_core._connect() as conn:
            rows = conn.execute("SELECT topic FROM autochat_recent_topics").fetchall()
        self.assertEqual([str(r[0]) for r in rows], ["Chủ đề A"])

        # Giả lập restart: cache RAM mất sạch, DB vẫn nhớ chủ đề A.
        schedulers.RECENT_AUTOCHAT_TOPICS.clear()
        choices = ["Chủ đề A", "Chủ đề B", "Chủ đề C"]
        idx = {"i": 0}

        def _next_topic() -> str:
            value = choices[idx["i"]]
            idx["i"] += 1
            return value

        with patch.object(schedulers, "pick_topic", side_effect=_next_topic):
            chosen = schedulers._pick_fresh_autochat_topic(7200)
        self.assertEqual(chosen, "Chủ đề B")
        with db_core._connect() as conn:
            rows2 = {str(r[0]) for r in conn.execute("SELECT topic FROM autochat_recent_topics").fetchall()}
        self.assertEqual(rows2, {"Chủ đề A", "Chủ đề B"})

    def test_het_han_sau_window_sec(self):
        with patch.object(schedulers.time, "time", return_value=1000.0):
            with patch.object(schedulers, "pick_topic", return_value="Chủ đề A"):
                schedulers._pick_fresh_autochat_topic(7200)
        schedulers.RECENT_AUTOCHAT_TOPICS.clear()
        # Sau 7201s (> window_sec): dòng cũ bị xoá nên chủ đề A được phép chọn lại.
        with patch.object(schedulers.time, "time", return_value=8201.0):
            with patch.object(schedulers, "pick_topic", return_value="Chủ đề A"):
                chosen = schedulers._pick_fresh_autochat_topic(7200)
        self.assertEqual(chosen, "Chủ đề A")
        with db_core._connect() as conn:
            rows = conn.execute("SELECT topic, used_at FROM autochat_recent_topics").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(str(rows[0][0]), "Chủ đề A")
        self.assertAlmostEqual(float(rows[0][1]), 8201.0)


class TestAutochatSemanticAndJudge(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.db_path = os.path.join(self.tmpdir.name, "embedding.db")
        self._p_db = patch.object(db_core, "DB_PATH", self.db_path)
        self._p_db.start()
        self.addCleanup(self._p_db.stop)
        self.addCleanup(db_core.close_all_connections)
        db_core.init_db()

    def test_mac_dinh_tat_khong_goi_api(self):
        env = {"AUTOCHAT_SEMANTIC_DEDUP": "", "AUTOCHAT_LLM_JUDGE_DEDUP": ""}
        with patch.dict(os.environ, env):
            self.assertFalse(ai_engine.is_autochat_semantic_dedup_enabled())
            self.assertFalse(ai_engine.is_autochat_llm_judge_enabled())
            with patch.object(
                ai_engine, "get_cached_gemini_clients", side_effect=AssertionError("không được gọi API")
            ):
                note = asyncio.run(ai_engine._autochat_extra_dedup_note("Câu mới", ["Câu cũ"]))
        self.assertEqual(note, "")
        with patch.dict(os.environ, {"AUTOCHAT_SEMANTIC_DEDUP": "1", "AUTOCHAT_LLM_JUDGE_DEDUP": "1"}):
            self.assertTrue(ai_engine.is_autochat_semantic_dedup_enabled())
            self.assertTrue(ai_engine.is_autochat_llm_judge_enabled())

    def test_cosine_similarity(self):
        self.assertAlmostEqual(ai_engine.cosine_similarity([1.0, 0.0], [1.0, 0.0]), 1.0)
        self.assertAlmostEqual(ai_engine.cosine_similarity([1.0, 0.0], [0.0, 1.0]), 0.0)
        self.assertAlmostEqual(ai_engine.cosine_similarity([1.0, 0.0], [0.8, 0.6]), 0.8)

    def test_lop2_nguong_cosine_va_cache_sqlite(self):
        vectors = {
            "Câu mới": [1.0, 0.0],
            "Câu trùng": [0.9, 0.1],
            "Câu lệch": [0.8, 0.6],
        }
        embed = AsyncMock(
            side_effect=lambda model, contents, **kwargs: SimpleNamespace(
                embeddings=[SimpleNamespace(values=vectors[contents])]
            )
        )
        client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(embed_content=embed)))
        with patch.object(ai_engine, "get_cached_gemini_clients", return_value=[(0, 1, client)]):
            dup, ok = asyncio.run(ai_engine._autochat_semantic_duplicate("Câu mới", ["Câu trùng"]))
            self.assertTrue(dup)
            self.assertTrue(ok)
            calls_first = embed.await_count
            self.assertEqual(calls_first, 2)
            # Gọi lại cùng cặp câu: vector đã cache trong SQLite -> không gọi API thêm.
            dup2, ok2 = asyncio.run(ai_engine._autochat_semantic_duplicate("Câu mới", ["Câu trùng"]))
            self.assertTrue(dup2)
            self.assertTrue(ok2)
            self.assertEqual(embed.await_count, calls_first)
            # cosine 0.8 < 0.82 -> không trùng
            dup3, ok3 = asyncio.run(ai_engine._autochat_semantic_duplicate("Câu mới", ["Câu lệch"]))
            self.assertFalse(dup3)
            self.assertTrue(ok3)

    def test_lop2_fail_open_khi_api_loi_va_timeout(self):
        embed = AsyncMock(side_effect=RuntimeError("embedding API down"))
        client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(embed_content=embed)))
        with patch.object(ai_engine, "get_cached_gemini_clients", return_value=[(0, 1, client)]):
            dup, ok = asyncio.run(ai_engine._autochat_semantic_duplicate("Câu mới", ["Câu cũ"]))
        self.assertFalse(dup)
        self.assertFalse(ok)

        async def slow_embed(*args, **kwargs):
            await asyncio.sleep(5)

        client2 = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(embed_content=slow_embed)))
        with (
            patch.object(ai_engine, "get_cached_gemini_clients", return_value=[(0, 1, client2)]),
            patch.object(ai_engine, "_AUTOCHAT_EMBED_TIMEOUT_SEC", 0.01),
        ):
            dup2, ok2 = asyncio.run(ai_engine._autochat_semantic_duplicate("Câu mới 2", ["Câu cũ 2"]))
        self.assertFalse(dup2)
        self.assertFalse(ok2)

    def test_vung_nghi_ngo_lop3(self):
        self.assertTrue(ai_engine.is_autochat_suspicion_zone(0.35))
        self.assertTrue(ai_engine.is_autochat_suspicion_zone(0.54))
        self.assertFalse(ai_engine.is_autochat_suspicion_zone(0.349))
        self.assertFalse(ai_engine.is_autochat_suspicion_zone(0.55))

    def test_lop3_chi_goi_trong_vung_nghi_ngo_va_khi_lop2_tat_loi(self):
        env_l3 = {"AUTOCHAT_SEMANTIC_DEDUP": "", "AUTOCHAT_LLM_JUDGE_DEDUP": "1"}
        with patch.dict(os.environ, env_l3):
            with (
                patch.object(ai_engine, "max_similarity_to_recent", return_value=0.40),
                patch.object(ai_engine, "_autochat_llm_judge_duplicate", new=AsyncMock(return_value=True)) as judge,
            ):
                note = asyncio.run(ai_engine._autochat_extra_dedup_note("Câu mới", ["Câu cũ"]))
            self.assertTrue(note)
            judge.assert_awaited_once()
            for score in (0.20, 0.60):
                with (
                    patch.object(ai_engine, "max_similarity_to_recent", return_value=score),
                    patch.object(
                        ai_engine, "_autochat_llm_judge_duplicate", new=AsyncMock(return_value=True)
                    ) as judge_out,
                ):
                    note_out = asyncio.run(ai_engine._autochat_extra_dedup_note("Câu mới", ["Câu cũ"]))
                self.assertEqual(note_out, "")
                judge_out.assert_not_awaited()

        env_both = {"AUTOCHAT_SEMANTIC_DEDUP": "1", "AUTOCHAT_LLM_JUDGE_DEDUP": "1"}
        # Lớp 2 bật và chạy thành công -> không gọi Lớp 3 dù điểm nằm vùng nghi ngờ.
        with patch.dict(os.environ, env_both):
            with (
                patch.object(ai_engine, "_autochat_semantic_duplicate", new=AsyncMock(return_value=(False, True))),
                patch.object(ai_engine, "max_similarity_to_recent", return_value=0.40),
                patch.object(
                    ai_engine, "_autochat_llm_judge_duplicate", new=AsyncMock(return_value=True)
                ) as judge_skip,
            ):
                note_skip = asyncio.run(ai_engine._autochat_extra_dedup_note("Câu mới", ["Câu cũ"]))
            self.assertEqual(note_skip, "")
            judge_skip.assert_not_awaited()
        # Lớp 2 lỗi (fail-open) -> rơi xuống Lớp 3.
        with patch.dict(os.environ, env_both):
            with (
                patch.object(ai_engine, "_autochat_semantic_duplicate", new=AsyncMock(return_value=(False, False))),
                patch.object(ai_engine, "max_similarity_to_recent", return_value=0.40),
                patch.object(
                    ai_engine, "_autochat_llm_judge_duplicate", new=AsyncMock(return_value=True)
                ) as judge_fallback,
            ):
                note_fb = asyncio.run(ai_engine._autochat_extra_dedup_note("Câu mới", ["Câu cũ"]))
            self.assertTrue(note_fb)
            judge_fallback.assert_awaited_once()

    def _judge_client(self, reply_text: str):
        gen = AsyncMock(return_value=SimpleNamespace(text=reply_text))
        return SimpleNamespace(
            aio=SimpleNamespace(models=SimpleNamespace(generate_content=gen)),
            models=SimpleNamespace(generate_content=MagicMock()),
        )

    def test_lop3_phan_hoi_co_khong_va_max_tokens_nho(self):
        for text, expected in (
            ("CO", True),
            ("CO.", True),
            ("CÓ", True),
            ("KHONG", False),
            ("KHÔNG", False),
            ("Khong.", False),
        ):
            client = self._judge_client(text)
            with patch.object(ai_engine, "get_cached_gemini_clients", return_value=[(0, 1, client)]):
                got = asyncio.run(ai_engine._autochat_llm_judge_duplicate("Câu mới", ["Câu cũ"]))
            self.assertEqual(got, expected, msg=text)

        client = self._judge_client("CO")
        fake_types = SimpleNamespace(GenerateContentConfig=lambda **kw: kw)
        with (
            patch.object(ai_engine, "types", fake_types),
            patch.object(ai_engine, "get_cached_gemini_clients", return_value=[(0, 1, client)]),
        ):
            asyncio.run(ai_engine._autochat_llm_judge_duplicate("Câu mới", ["Câu cũ"]))
        call_kwargs = client.aio.models.generate_content.await_args.kwargs
        self.assertEqual(call_kwargs["config"]["max_output_tokens"], 8)
        self.assertIn("CO hoặc KHONG", call_kwargs["contents"])

    def test_lop3_fail_open_khi_api_loi_va_timeout(self):
        gen = AsyncMock(side_effect=RuntimeError("judge down"))
        client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=gen)))
        with patch.object(ai_engine, "get_cached_gemini_clients", return_value=[(0, 1, client)]):
            got = asyncio.run(ai_engine._autochat_llm_judge_duplicate("Câu mới", ["Câu cũ"]))
        self.assertFalse(got)

        async def slow_gen(*args, **kwargs):
            await asyncio.sleep(5)

        client2 = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=slow_gen)))
        with (
            patch.object(ai_engine, "get_cached_gemini_clients", return_value=[(0, 1, client2)]),
            patch.object(ai_engine, "_AUTOCHAT_JUDGE_TIMEOUT_SEC", 0.01),
        ):
            got2 = asyncio.run(ai_engine._autochat_llm_judge_duplicate("Câu mới", ["Câu cũ"]))
        self.assertFalse(got2)

    def _fake_reply_client(self, outputs):
        fake_aio_gen = AsyncMock(side_effect=[SimpleNamespace(text=t) for t in outputs])
        return SimpleNamespace(
            _api_key="k_autochat_test",
            aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_aio_gen)),
            models=SimpleNamespace(generate_content=MagicMock()),
        ), fake_aio_gen

    def _fake_chars(self, client):
        return {
            "characters": {
                "char_1": {"name": "Jessica", "prompt": "sys", "client": client},
                "char_2": {"name": "Mị Tỷ", "prompt": "sys", "client": client},
            }
        }

    def _fake_types(self):
        return SimpleNamespace(
            GenerateContentConfig=lambda **kw: kw,
            ThinkingConfig=lambda **kw: kw,
            Part=SimpleNamespace(from_bytes=lambda **kw: kw),
        )

    def test_auto_chat_retry_toi_da_1_lan_khi_lop2_phat_trung(self):
        client, fake_aio_gen = self._fake_reply_client(
            ["Câu đầu tiên về Biện Kinh.", "Câu thứ hai nói chuyện khác hẳn.", "Câu dự phòng."]
        )
        dedup_note = AsyncMock(return_value="[TRÁNH LẶP Ý Ở LƯỢT NÀY]: Hãy nói câu khác.")
        with (
            patch.object(ai_engine, "types", self._fake_types()),
            patch.object(ai_engine, "get_characters_config", return_value=self._fake_chars(client)),
            patch.object(ai_engine, "get_cached_gemini_clients", return_value=[(0, 1, client)]),
            patch.object(ai_engine, "build_thinking_context", return_value=""),
            patch.object(ai_engine, "format_history", return_value=""),
            patch.object(ai_engine, "_safe_recent_speaker_messages", return_value=[]),
            patch.object(ai_engine, "_safe_recent_messages_for_speakers", return_value=[]),
            patch.object(ai_engine, "is_too_similar_to_recent", return_value=False),
            patch.object(ai_engine, "_autochat_extra_dedup_note", new=dedup_note),
            patch.object(ai_engine, "check_channel_token_budget", return_value=(True, 0, 100000)),
            patch.object(ai_engine, "record_api_usage"),
            patch.object(ai_engine, "record_channel_token_usage"),
            patch.object(ai_engine, "set_cached_reply"),
        ):
            result = asyncio.run(
                ai_engine.generate_reply_async("char_1", "[AUTOCHAT] Hãy nói gì đó", target_channel_id=999)
            )
        self.assertEqual(result, "Câu thứ hai nói chuyện khác hẳn.")
        self.assertEqual(fake_aio_gen.await_count, 2)
        dedup_note.assert_awaited_once()

    def test_chat_thuong_khong_goi_lop_2_3_du_bat_co(self):
        client, fake_aio_gen = self._fake_reply_client(["Chào tỷ, hôm nay trời đẹp lắm."])
        dedup_note = AsyncMock(side_effect=AssertionError("Chat thường không được chạm Lớp 2/3"))
        env = {"AUTOCHAT_SEMANTIC_DEDUP": "1", "AUTOCHAT_LLM_JUDGE_DEDUP": "1"}
        with (
            patch.dict(os.environ, env),
            patch.object(ai_engine, "types", self._fake_types()),
            patch.object(ai_engine, "get_characters_config", return_value=self._fake_chars(client)),
            patch.object(ai_engine, "get_cached_gemini_clients", return_value=[(0, 1, client)]),
            patch.object(ai_engine, "build_thinking_context", return_value=""),
            patch.object(ai_engine, "format_history", return_value=""),
            patch.object(ai_engine, "_safe_recent_speaker_messages", return_value=[]),
            patch.object(ai_engine, "_safe_recent_messages_for_speakers", return_value=[]),
            patch.object(ai_engine, "_autochat_extra_dedup_note", new=dedup_note),
            patch.object(ai_engine, "check_channel_token_budget", return_value=(True, 0, 100000)),
            patch.object(ai_engine, "record_api_usage"),
            patch.object(ai_engine, "record_channel_token_usage"),
            patch.object(ai_engine, "build_reply_cache_key", return_value=""),
            patch.object(ai_engine, "get_cached_reply", return_value=None),
            patch.object(ai_engine, "set_cached_reply"),
        ):
            result = asyncio.run(ai_engine.generate_reply_async("char_1", "Hỏi thời tiết", target_channel_id=999))
        self.assertTrue(result)
        self.assertEqual(fake_aio_gen.await_count, 1)
        dedup_note.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
