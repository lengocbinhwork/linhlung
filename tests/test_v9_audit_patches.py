"""Hồi quy V9 — vá kiểm toán pháp y v4 (29/12/2026): P0 → P1 → P2.

P0: fallback cảm xúc Mị Tỷ + dọn emoji lỗi (DB-6), channel_id phòng ảo (DB-1),
    cộng thống kê thắng/thua đèn giao thông (DB-2), cột currency sổ cái (DB-3).
P1: chặn lặp character_thoughts + cooldown 60s (DB-4), chặn lặp tọa độ short_memory (DB-5),
    embedding 768 chiều + dọn cache cũ.
P2: giảm chiều cache embedding, dedupe FTS5 + lọc ghi chú rác (DB-7), dọn
    game_cooldowns / ai_reply_cache hết hạn (DB-8), đồng bộ .env.example / events_data.
"""
from __future__ import annotations
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import asyncio
import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import core.config as config
import services.db_core as db_core
import services.fts_search as fts_search
from core import ai_engine, memory_engine
from services import utils as su

ROOT = Path(__file__).resolve().parents[1]


class _DbCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "v9.db")
        self.bak_dir = os.path.join(self.tmpdir.name, "backups")
        os.makedirs(self.bak_dir, exist_ok=True)
        self._p1 = patch.object(config, "DB_PATH", self.db_path)
        self._p2 = patch.object(db_core, "DB_PATH", self.db_path)
        self._p3 = patch.object(db_core, "BACKUP_DIR", self.bak_dir)
        self._p1.start()
        self._p2.start()
        self._p3.start()
        db_core.close_all_connections()
        db_core.init_db()

    def tearDown(self):
        db_core.close_all_connections()
        self._p1.stop()
        self._p2.stop()
        self._p3.stop()
        self.tmpdir.cleanup()

    def _rows(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with db_core._connect() as conn:
            return conn.execute(sql, params).fetchall()


# ==============================================================================
# P0-1 / DB-6 — fallback cảm xúc Mị Tỷ + dọn emoji lỗi
# ==============================================================================
class TestEmotionFallbackChar2(unittest.TestCase):
    def test_chuoi_rong_char_2_khong_ra_angry(self):
        emo = su.detect_emotion_from_text("", char_key="char_2")
        self.assertNotEqual(emo, "angry")
        self.assertEqual(emo, "happy")

    def test_cau_trung_tinh_char_2_khong_ra_angry(self):
        emo = su.detect_emotion_from_text("Hôm nay trời đẹp quá, mọi người khỏe không?", char_key="char_2")
        self.assertNotEqual(emo, "angry")
        self.assertEqual(emo, "happy")

    def test_cau_than_thien_kem_emoji_angry_bi_don(self):
        raw = "Chào cả nhà nha \u2694\ufe0f\U0001F624\U0001F4A2\ufffd :smile: lúc 20:30:45 <:Htln:1581256609462493264>"
        cleaned = su.clean_broken_or_mismatched_emojis(raw, "char_2")
        for bad in ("\u2694", "\U0001F624", "\U0001F4A2", "\ufffd", ":smile:", "<:Htln:"):
            self.assertNotIn(bad, cleaned)
        self.assertIn("Chào cả nhà nha", cleaned)
        self.assertIn("20:30:45", cleaned)
        self.assertNotIn("  ", cleaned)
        # Sau khi dọn, cảm xúc không còn bị emoji chiến đấu dẫn sang angry.
        self.assertNotEqual(su.detect_emotion_from_text(cleaned, char_key="char_2"), "angry")

    def test_cau_gian_that_giu_emoji_va_van_la_angry(self):
        raw = "Cút ngay khỏi đây \u2694\ufe0f\U0001F624"
        cleaned = su.clean_broken_or_mismatched_emojis(raw, "char_2")
        self.assertIn("\u2694", cleaned)
        self.assertIn("\U0001F624", cleaned)
        self.assertEqual(su.detect_emotion_from_text(raw, char_key="char_2"), "angry")

    def test_custom_emoji_cua_nhan_vat_khac_bi_don(self):
        cleaned = su.clean_broken_or_mismatched_emojis("Vui quá <:Htln:1581256609462493264> ✨", "char_1")
        self.assertNotIn("<:Htln:", cleaned)
        self.assertNotIn("1581256609462493264", cleaned)
        self.assertNotIn("< ", cleaned)
        self.assertIn("✨", cleaned)

    def test_postprocess_model_output_don_emoji_char_2(self):
        raw = "[TRA_LOI]Chào cả nhà nha \u2694\ufe0f\U0001F624[/TRA_LOI]"
        out = ai_engine._postprocess_model_output("char_2", raw, "", "", "", "", False)
        self.assertNotIn("\u2694", out)
        self.assertNotIn("\U0001F624", out)
        self.assertIn("Chào cả nhà nha", out)


class TestAppendMemoryCleanupAndCoords(_DbCase):
    def test_append_memory_don_emoji_theo_ten_nhan_vat(self):
        memory_engine.append_memory("Mị Tỷ", "Chào cả nhà nha \u2694\ufe0f\U0001F624", write_log=False)
        memory_engine.append_memory("Jessica", "Vui quá <:Htln:1581256609462493264>", write_log=False)
        rows = self._rows("SELECT speaker, text FROM short_memory ORDER BY id")
        self.assertEqual(len(rows), 2)
        self.assertNotIn("\u2694", rows[0]["text"])
        self.assertNotIn("\U0001F624", rows[0]["text"])
        self.assertNotIn("<:Htln:", rows[1]["text"])
        self.assertNotIn("1581256609462493264", rows[1]["text"])

    def test_chan_lap_toa_do_trong_8_tin_gan_nhat(self):
        memory_engine.append_memory("Jessica", "Đi tới Liên Vân Trại (1143, 841) nhé", write_log=False)
        # Cùng tọa độ nhưng đổi tên địa danh -> bị chặn (không ghi thêm).
        memory_engine.append_memory("Jessica", "Đi tới Huyễn Cảnh Mật Thất (1143, 841) nhé", write_log=False)
        memory_engine.append_memory("Mị Tỷ", "(1143,841) chỗ này quen nè", write_log=False)
        rows = self._rows("SELECT text FROM short_memory")
        self.assertEqual(len(rows), 1)

        # Tọa độ khác -> được phép ghi.
        memory_engine.append_memory("Jessica", "Ghé (905, 593) xem thử", write_log=False)
        self.assertEqual(len(self._rows("SELECT id FROM short_memory")), 2)

    def test_toa_do_cu_ngoai_8_tin_khong_chan(self):
        memory_engine.append_memory("Jessica", "Mốc đầu (111, 222)", write_log=False)
        for i in range(8):
            memory_engine.append_memory("Jessica", f"Tin trung gian số {i} không tọa độ", write_log=False)
        memory_engine.append_memory("Jessica", "Mốc cũ nhắc lại (111, 222)", write_log=False)
        rows = self._rows("SELECT text FROM short_memory WHERE text LIKE '%(111, 222)%'")
        self.assertEqual(len(rows), 2)


# ==============================================================================
# P0 DB-1 — channel_id kênh thật thay vì mã phòng ảo
# ==============================================================================
class _FakeChannel:
    def __init__(self, cid: int):
        self.id = cid
        self.sent: list[str] = []

    async def send(self, content=None, **kwargs):
        self.sent.append(str(content or ""))
        msg = MagicMock()
        msg.edit = AsyncMock()
        return msg


class TestGamePanelChannelId(_DbCase):
    def test_ephemeral_channel_khong_bi_lay_lam_channel_id(self):
        import community.game_panels as gp
        from shared.interaction_shim import EphemeralChannel

        real_id = 1578032822860521523
        uid = 1540727350851805184
        inter = SimpleNamespace(
            user=SimpleNamespace(id=uid),
            channel=SimpleNamespace(id=real_id),
            channel_id=real_id,
        )
        eph = EphemeralChannel(inter)
        # id phòng ảo ghép channel_id + discord_id (39 chữ số) — không phải snowflake kênh.
        self.assertGreaterEqual(eph.id, 10**38)
        self.assertEqual(gp._resolve_real_channel_id(eph), real_id)
        self.assertEqual(gp._resolve_real_channel_id(SimpleNamespace(id=real_id)), real_id)

        # Kênh ảo không có public_channel -> lùi về parent_id (kênh thật).
        eph_no_pub = SimpleNamespace(private=True, public_channel=None, parent_id=real_id, id=eph.id)
        self.assertEqual(gp._resolve_real_channel_id(eph_no_pub), real_id)

    def test_launch_panel_luu_dung_channel_id_that(self):
        import community.game_panels as gp

        ch = _FakeChannel(cid=999001)
        async def _run():
            with patch.object(gp, "_ROUND_DURATION_SEC", 0.01):
                await gp._launch_panel(ch, "giaothong")
                await asyncio.sleep(0.15)
        asyncio.run(_run())
        rows = self._rows("SELECT game_type, channel_id FROM game_rounds WHERE game_type = 'giaothong' ORDER BY created_at DESC LIMIT 1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(str(rows[0]["channel_id"]), "999001")
        self.assertLess(len(str(rows[0]["channel_id"])), 25)


# ==============================================================================
# P0 DB-2 — cộng total_won / total_lost khi thắng/thua đèn giao thông
# ==============================================================================
class TestTrafficGameStats(_DbCase):
    def test_settle_traffic_win_cong_total_won(self):
        import community.game_panels as gp
        import economy.economy_plus as ep

        ep.add_currency("u_win", "Winner", "nganphieu", 1000)
        # Ví mới có thể kèm thưởng chào mừng -> cố định đúng 1000 để kiểm số học.
        with db_core._connect() as conn:
            conn.execute("UPDATE economy_wallets SET balance = 1000 WHERE discord_id = 'u_win'")
            conn.commit()
        st = {"game_key": "giaothong", "round_id": "tlw1", "round_no": 1, "active": True, "bets": {}}
        ok, _ = gp.place_round_bet(st, "u_win", "Winner", "xanh", 1000)
        self.assertTrue(ok)
        gp.settle_traffic_round(st, "xanh")  # x1.9 -> payout 1900, profit 900
        row = self._rows("SELECT total_won, total_lost FROM game_stats WHERE discord_id = 'u_win'")[0]
        self.assertEqual(int(row["total_won"]), 900)
        self.assertEqual(int(row["total_lost"]), 0)
        self.assertEqual(ep.get_multi_wallet("u_win")["nganphieu"], 1900)

    def test_settle_traffic_loss_cong_total_lost(self):
        import community.game_panels as gp
        import economy.economy_plus as ep

        ep.add_currency("u_lose", "Loser", "nganphieu", 1000)
        with db_core._connect() as conn:
            conn.execute("UPDATE economy_wallets SET balance = 1000 WHERE discord_id = 'u_lose'")
            conn.commit()
        st = {"game_key": "giaothong", "round_id": "tll1", "round_no": 1, "active": True, "bets": {}}
        ok, _ = gp.place_round_bet(st, "u_lose", "Loser", "do", 400)
        self.assertTrue(ok)
        gp.settle_traffic_round(st, "xanh")
        row = self._rows("SELECT total_won, total_lost FROM game_stats WHERE discord_id = 'u_lose'")[0]
        self.assertEqual(int(row["total_won"]), 0)
        self.assertEqual(int(row["total_lost"]), 400)

    def test_hilo_va_baucua_cung_cong_thong_ke(self):
        import community.game_panels as gp
        import economy.economy_plus as ep

        ep.add_currency("u_hilo", "Hilo", "nganphieu", 5000)
        st = {"game_key": "caothap", "round_id": "hl9", "active": True, "bets": {}}
        ok, _ = gp.place_round_bet(st, "u_hilo", "Hilo", "cao", 500)
        self.assertTrue(ok)
        gp.settle_hilo_round(st, 9, 12)
        row = self._rows("SELECT total_won FROM game_stats WHERE discord_id = 'u_hilo'")[0]
        self.assertEqual(int(row["total_won"]), 500)

        ep.add_currency("u_bc", "BauCua", "nganphieu", 5000)
        st2 = {"game_key": "baucua", "round_id": "bc9", "active": True, "bets": {}}
        ok2, _ = gp.place_round_bet(st2, "u_bc", "BauCua", "bau", 1000)
        self.assertTrue(ok2)
        gp.settle_baucua_round(st2, ["bau", "bau", "ca"])  # payout 3000, profit 2000
        row2 = self._rows("SELECT total_won FROM game_stats WHERE discord_id = 'u_bc'")[0]
        self.assertEqual(int(row2["total_won"]), 2000)

    def test_lenh_sgt_tay_cung_cong_thong_ke(self):
        import economy.economy_plus as ep
        import economy.economy_router as er

        ep.add_currency("u_cmd", "Cmd", "nganphieu", 1000)
        with db_core._connect() as conn:
            conn.execute("UPDATE economy_wallets SET balance = 1000 WHERE discord_id = 'u_cmd'")
            conn.commit()
        msg = SimpleNamespace(channel=SimpleNamespace(send=AsyncMock()))
        with patch.object(er, "_roll_traffic_light", return_value="xanh"):
            asyncio.run(er._handle_traffic_light(msg, ["xanh", "1000"], "u_cmd", "Cmd"))
        row = self._rows("SELECT total_won FROM game_stats WHERE discord_id = 'u_cmd'")[0]
        self.assertEqual(int(row["total_won"]), 900)

        ep.add_currency("u_cmd2", "Cmd2", "nganphieu", 1000)
        with patch.object(er, "_roll_traffic_light", return_value="do"):
            asyncio.run(er._handle_traffic_light(msg, ["xanh", "300"], "u_cmd2", "Cmd2"))
        row2 = self._rows("SELECT total_lost FROM game_stats WHERE discord_id = 'u_cmd2'")[0]
        self.assertEqual(int(row2["total_lost"]), 300)


# ==============================================================================
# P0 DB-3 — cột currency trong game_transactions
# ==============================================================================
class TestGameTransactionsCurrency(_DbCase):
    def test_cot_currency_ton_tai_va_mac_dinh_nganphieu(self):
        import community.community_core as cc

        cols = {str(r["name"]): r for r in self._rows("PRAGMA table_info(game_transactions)")}
        self.assertIn("currency", cols)
        cc.record_tx("u3", "daily", 70, 170, "Test daily")
        row = self._rows("SELECT currency FROM game_transactions WHERE discord_id = 'u3'")[0]
        self.assertEqual(row["currency"], "nganphieu")

    def test_migration_v15_len_v16_them_cot_currency(self):
        with db_core._connect() as conn:
            conn.execute("ALTER TABLE game_transactions DROP COLUMN currency")
            conn.execute("PRAGMA user_version = 15;")
            conn.commit()
        db_core.close_all_connections()
        db_core.init_db()
        cols = {str(r["name"]) for r in self._rows("PRAGMA table_info(game_transactions)")}
        self.assertIn("currency", cols)
        ver = self._rows("PRAGMA user_version")[0][0]
        self.assertEqual(int(ver), 16)

    def test_admin_gift_xu_ghi_dung_don_vi(self):
        import economy.economy_plus as ep

        ep.add_currency("u8", "Eight", "nganphieu", 1)
        ep.admin_gift_all("xu", 5, "Test tặng Xu")
        rows = self._rows("SELECT currency, amount FROM game_transactions WHERE tx_type = 'admin_gift' AND discord_id = 'u8'")
        self.assertTrue(rows)
        self.assertTrue(all(r["currency"] == "xu" for r in rows))

    def test_admin_adjust_va_transfer_ghi_dung_currency(self):
        import economy.economy_plus as ep

        ep.admin_adjust_currency("u4", "Four", "vanngocmay", 3, "Test")
        row = self._rows("SELECT currency FROM game_transactions WHERE discord_id = 'u4' AND tx_type = 'admin_add'")[0]
        self.assertEqual(row["currency"], "vanngocmay")

        ep.add_currency("u5", "Five", "xu", 10)
        ok, _ = ep.transfer_currency("u5", "Five", "u6", "Six", "xu", 4)
        self.assertTrue(ok)
        rows = self._rows(
            "SELECT tx_type, currency FROM game_transactions WHERE tx_type IN ('transfer_out', 'transfer_in') "
            "AND discord_id IN ('u5', 'u6') ORDER BY id"
        )
        self.assertEqual([r["tx_type"] for r in rows], ["transfer_out", "transfer_in"])
        self.assertTrue(all(r["currency"] == "xu" for r in rows))

    def test_refund_pending_bet_ghi_dung_currency(self):
        db_core.record_pending_bet("r_xu", "taixiu", "u7", 250, "Seven", currency="xu")
        with db_core._connect() as conn:
            conn.execute("UPDATE pending_bets SET created_ts = ?", (time.time() - 300.0,))
            conn.commit()
        refunded = db_core.refund_stale_pending_bets(max_age_sec=120.0)
        self.assertEqual(len(refunded), 1)
        row = self._rows("SELECT currency, amount FROM game_transactions WHERE tx_type = 'refund' AND discord_id = 'u7'")[0]
        self.assertEqual(row["currency"], "xu")
        self.assertEqual(int(row["amount"]), 250)


# ==============================================================================
# P1 — embedding 768 chiều + cache cũ
# ==============================================================================
class TestEmbedding768(_DbCase):
    def _fake_types(self):
        def _cfg(output_dimensionality=None):
            return SimpleNamespace(output_dimensionality=output_dimensionality)
        return SimpleNamespace(EmbedContentConfig=_cfg)

    def test_embed_async_xin_config_768_chieu(self):
        seen: dict[str, object] = {}

        async def fake_embed(model=None, contents=None, config=None):
            seen["config"] = config
            return SimpleNamespace(embeddings=[SimpleNamespace(values=[0.1] * 768)])

        client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(embed_content=fake_embed)))
        with patch.object(ai_engine, "types", self._fake_types()):
            vec = asyncio.run(ai_engine._embed_text_async(client, "gemini-embedding-001", "xin chào"))
        self.assertEqual(len(vec), 768)
        cfg = seen["config"]
        self.assertIsNotNone(cfg)
        self.assertEqual(getattr(cfg, "output_dimensionality", None), 768)

    def test_embed_sync_xin_config_768_va_tuong_thich_sdk_cu(self):
        seen: dict[str, object] = {}

        def embed_ok(model=None, contents=None, config=None):
            seen["config"] = config
            return SimpleNamespace(embedding=SimpleNamespace(values=[0.2] * 768))

        client = SimpleNamespace(models=SimpleNamespace(embed_content=embed_ok))
        with patch.object(ai_engine, "types", self._fake_types()):
            vec = ai_engine._embed_text_sync(client, "gemini-embedding-001", "chào")
        self.assertEqual(len(vec), 768)
        self.assertEqual(getattr(seen["config"], "output_dimensionality", None), 768)

        # SDK cũ không nhận tham số config -> tự thử lại không config.
        calls: list[dict] = []

        def embed_old(model=None, contents=None, **kwargs):
            calls.append(kwargs)
            if kwargs:
                raise TypeError("unexpected keyword 'config'")
            return SimpleNamespace(embedding=SimpleNamespace(values=[0.3] * 768))

        client_old = SimpleNamespace(models=SimpleNamespace(embed_content=embed_old))
        with patch.object(ai_engine, "types", self._fake_types()):
            vec_old = ai_engine._embed_text_sync(client_old, "gemini-embedding-001", "chào")
        self.assertEqual(len(vec_old), 768)
        self.assertEqual(len(calls), 2)

    def test_cache_3072_chieu_bi_coi_la_miss_va_bi_don(self):
        model = "gemini-embedding-001"
        key = ai_engine._embedding_cache_key("câu cũ", model)
        legacy_vec = json.dumps([0.01] * 3072, separators=(",", ":"))
        with db_core._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO autochat_embedding_cache (text_hash, vector_json, model, created_ts) VALUES (?, ?, ?, ?)",
                (key, legacy_vec, model, time.time()),
            )
            conn.commit()
        self.assertIsNone(ai_engine._load_cached_embedding("câu cũ", model))

        self.assertEqual(ai_engine.purge_legacy_embedding_cache(), 1)
        rows = self._rows("SELECT text_hash FROM autochat_embedding_cache")
        self.assertEqual(rows, [])

    def test_luu_cache_moi_tu_don_dong_cu_qua_kho(self):
        model = "gemini-embedding-001"
        key_old = ai_engine._embedding_cache_key("câu legacy", model)
        with db_core._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO autochat_embedding_cache (text_hash, vector_json, model, created_ts) VALUES (?, ?, ?, ?)",
                (key_old, json.dumps([0.01] * 3072, separators=(",", ":")), model, time.time()),
            )
            conn.commit()
        ai_engine._store_cached_embedding("câu mới", model, [0.1] * 768)
        keys = {str(r["text_hash"]) for r in self._rows("SELECT text_hash FROM autochat_embedding_cache")}
        self.assertNotIn(key_old, keys)
        self.assertEqual(len(keys), 1)
        self.assertEqual(len(ai_engine._load_cached_embedding("câu mới", model) or []), 768)

        # Vector quá khổ không được ghi vào cache.
        ai_engine._store_cached_embedding("câu quá khổ", model, [0.1] * 3072)
        keys2 = {str(r["text_hash"]) for r in self._rows("SELECT text_hash FROM autochat_embedding_cache")}
        self.assertEqual(keys2, keys)


# ==============================================================================
# P2 — dọn FTS5, dữ liệu sự kiện, .env.example, DB-8
# ==============================================================================
class TestFtsDedupeAndJunk(_DbCase):
    def test_rebuild_fts_bo_trung_va_ghi_chu_rac(self):
        with db_core._connect() as conn:
            conn.execute(
                "INSERT INTO knowledge (category, subject, fact, source, pinned, score, updated_at) "
                "VALUES ('meo_game', 'Mẹo Trùng', 'Fact đầu tiên về mẹo trùng', 'test', 0, 1, '2026-12-29 10:00')"
            )
            conn.execute(
                "INSERT INTO knowledge (category, subject, fact, source, pinned, score, updated_at) "
                "VALUES ('meo_game', 'Mẹo Trùng', 'Fact thứ hai cũng cùng subject', 'test', 0, 1, '2026-12-29 10:00')"
            )
            conn.execute(
                "INSERT INTO knowledge (category, subject, fact, source, pinned, score, updated_at) "
                "VALUES ('meo_game', 'Kỳ ngộ Hàng Châu', "
                "'Jessie muốn lưu danh sách các kỳ ngộ tại bản đồ Hàng Châu trong game Nghịch Thủy Hàn.', "
                "'Jessie', 0, 1, '2026-12-29 10:00')"
            )
            conn.commit()
            n = fts_search.sync_all_knowledge_fts(conn)
            conn.commit()
            rows = conn.execute(
                "SELECT source_key, title FROM knowledge_fts WHERE source_type = 'knowledge'"
            ).fetchall()
        self.assertEqual(n, 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(str(rows[0]["title"]), "Mẹo Trùng")
        self.assertNotIn("Kỳ ngộ Hàng Châu", [str(r["title"]) for r in rows])

    def test_snapshot_bo_ghi_chu_rac(self):
        snap = Path(self.tmpdir.name) / "snap.json"
        snap.write_text(
            json.dumps(
                [
                    {
                        "category": "meo_game",
                        "subject": "Kỳ ngộ Hàng Châu",
                        "fact": "Jessie muốn lưu danh sách các kỳ ngộ tại bản đồ Hàng Châu trong game Nghịch Thủy Hàn.",
                    },
                    {"category": "meo_game", "subject": "Mốc thật", "fact": "Mốc thật nằm ở Hàng Châu, tọa độ (905, 593)."},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        entries = fts_search._load_snapshot_entries(str(snap))
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0][3], "Mốc thật")

    def test_index_json_khong_co_source_key_trung(self):
        with db_core._connect() as conn:
            conn.execute(
                "INSERT INTO knowledge (category, subject, fact, source, pinned, score, updated_at) "
                "VALUES ('thanh_vien', 'Trùng Nhau', 'Fact một', 'test', 0, 1, '2026-12-29 10:00')"
            )
            conn.execute(
                "INSERT INTO knowledge (category, subject, fact, source, pinned, score, updated_at) "
                "VALUES ('thanh_vien', 'Trùng Nhau', 'Fact hai', 'test', 0, 1, '2026-12-29 10:00')"
            )
            conn.commit()
        counts = fts_search.index_json_knowledge_sources()
        self.assertEqual(counts["total"], sum(v for k, v in counts.items() if k != "total"))
        dup = self._rows(
            "SELECT source_type, source_key, COUNT(*) c FROM knowledge_fts "
            "GROUP BY source_type, source_key HAVING c > 1"
        )
        self.assertEqual(dup, [])


class TestRetentionPruneExpired(_DbCase):
    def test_prune_game_cooldowns_va_ai_reply_cache(self):
        now_ts = time.time()
        with db_core._connect() as conn:
            conn.execute(
                "INSERT INTO game_cooldowns (discord_id, action, ready_ts) VALUES ('u1', 'fish', ?)",
                (now_ts - 100.0,),
            )
            conn.execute(
                "INSERT INTO game_cooldowns (discord_id, action, ready_ts) VALUES ('u1', 'mine', ?)",
                (now_ts + 3600.0,),
            )
            conn.execute(
                "INSERT INTO ai_reply_cache (cache_key, char_key, reply_text, expires_ts, created_ts) VALUES ('k_old', 'char_1', 'cũ', ?, ?)",
                (now_ts - 50.0, now_ts - 500.0),
            )
            conn.execute(
                "INSERT INTO ai_reply_cache (cache_key, char_key, reply_text, expires_ts, created_ts) VALUES ('k_new', 'char_1', 'mới', ?, ?)",
                (now_ts + 3600.0, now_ts),
            )
            conn.commit()
        self.assertEqual(db_core.prune_expired_game_cooldowns(now_ts), 1)
        self.assertEqual(db_core.prune_expired_ai_reply_cache(now_ts), 1)
        self.assertEqual([r["action"] for r in self._rows("SELECT action FROM game_cooldowns")], ["mine"])
        self.assertEqual([r["cache_key"] for r in self._rows("SELECT cache_key FROM ai_reply_cache")], ["k_new"])

    def test_retention_vacuum_tu_don_dong_het_han(self):
        now_ts = time.time()
        with db_core._connect() as conn:
            conn.execute(
                "INSERT INTO game_cooldowns (discord_id, action, ready_ts) VALUES ('u2', 'hunt', ?)",
                (now_ts - 10.0,),
            )
            conn.execute(
                "INSERT INTO ai_reply_cache (cache_key, char_key, reply_text, expires_ts, created_ts) VALUES ('k2', 'char_2', 'hết hạn', ?, ?)",
                (now_ts - 10.0, now_ts - 100.0),
            )
            conn.commit()
        fake_stats = {"auto_vacuum": 1, "freelist_count": 0, "page_count": 10, "page_size": 4096, "freelist_ratio": 0.0}
        with patch.object(db_core, "get_db_space_stats", return_value=fake_stats):
            db_core.run_auto_maintenance_vacuum()
        self.assertEqual(self._rows("SELECT 1 FROM game_cooldowns WHERE action = 'hunt'"), [])
        self.assertEqual(self._rows("SELECT 1 FROM ai_reply_cache WHERE cache_key = 'k2'"), [])


class TestRepairScript(_DbCase):
    def _make_backup(self, dest: str) -> str:
        src = sqlite3.connect(self.db_path)
        dst = sqlite3.connect(dest)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return dest

    def test_dry_run_khong_ghi_gi(self):
        from scripts import repair_v9_audit_db as rp

        bad_cid = "157803282286052152301540727350851805184"
        with db_core._connect() as conn:
            conn.execute(
                "INSERT INTO game_rounds (round_id, game_type, channel_id, created_at) VALUES ('r70yir', 'giaothong', ?, '2026-12-26 22:05:57')",
                (bad_cid,),
            )
            conn.execute(
                "INSERT INTO short_memory (speaker, text, created_at) VALUES ('Mị Tỷ', 'Chào cả nhà \u2694\ufe0f', '2026-12-26 22:00:00')"
            )
            conn.commit()
        msgs = rp.run_repair(self.db_path, set(rp._ALL_ACTIONS), apply=False)
        self.assertTrue(any("DRY-RUN" in m for m in msgs))
        with db_core._connect() as conn:
            self.assertEqual(
                conn.execute("SELECT channel_id FROM game_rounds WHERE round_id = 'r70yir'").fetchone()[0],
                bad_cid,
            )
            text = conn.execute("SELECT text FROM short_memory").fetchone()[0]
        self.assertIn("\u2694", text)

    def test_apply_bat_buoc_backup_va_hop_le(self):
        from scripts import repair_v9_audit_db as rp

        with db_core._connect() as conn:
            conn.execute(
                "INSERT INTO game_rounds (round_id, game_type, channel_id, created_at) VALUES "
                "('r70yir', 'giaothong', '157803282286052152301540727350851805184', '2026-12-26 22:05:57')"
            )
            conn.execute(
                "INSERT INTO short_memory (speaker, text, created_at) VALUES "
                "('Mị Tỷ', 'Chào cả nhà \u2694\ufe0f :smile:', '2026-12-26 22:00:00')"
            )
            conn.execute(
                "INSERT INTO game_cooldowns (discord_id, action, ready_ts) VALUES ('u1', 'fish', ?)",
                (time.time() - 100.0,),
            )
            conn.commit()
        with self.assertRaises(RuntimeError):
            rp.run_repair(self.db_path, {"rounds"}, apply=True, backup_path=None)
        with self.assertRaises(RuntimeError):
            rp.run_repair(self.db_path, {"rounds"}, apply=True, backup_path=os.path.join(self.tmpdir.name, "missing.db"))

        backup = self._make_backup(os.path.join(self.tmpdir.name, "backup_ok.db"))
        msgs = rp.run_repair(self.db_path, {"rounds", "short_memory", "prune_expired"}, apply=True, backup_path=backup)
        self.assertTrue(any("snapshot" in m for m in msgs))
        self.assertEqual(len(list(Path(self.tmpdir.name, "backups").glob("pre_v9_repair_*.db"))), 1)
        with db_core._connect() as conn:
            self.assertEqual(
                conn.execute("SELECT channel_id FROM game_rounds WHERE round_id = 'r70yir'").fetchone()[0],
                "1578032822860521523",
            )
            text = conn.execute("SELECT text FROM short_memory").fetchone()[0]
            self.assertNotIn("\u2694", text)
            self.assertNotIn(":smile:", text)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM game_cooldowns").fetchone()[0], 0)


class TestEventAndEnvData(unittest.TestCase):
    def test_events_data_bo_su_kien_da_qua_va_giu_tet_2027(self):
        data = json.loads((ROOT / "data" / "events_data.json").read_text(encoding="utf-8"))
        reminder_ids = {str(ev.get("id")) for ev in data.get("GUILD_REMINDER_EVENTS") or []}
        holiday_ids = {str(ev.get("id")) for ev in data.get("HOLIDAY_EVENTS") or []}
        self.assertNotIn("giai_cuu_my_nhan_next_sat", reminder_ids)
        self.assertNotIn("noel_2026", holiday_ids)
        self.assertIn("tet_duong_lich_2027", holiday_ids)
        self.assertIn("tet_nguyen_dan_2027", holiday_ids)

    def test_env_example_co_embed_model_va_khop_mac_dinh(self):
        env_src = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("AUTOCHAT_EMBED_MODEL=gemini-embedding-001", env_src)
        self.assertIn("AUTOCHAT_EMBED_CACHE_TTL_HOURS=72", env_src)
        self.assertEqual(ai_engine._AUTOCHAT_EMBED_DIM, 768)


if __name__ == "__main__":
    unittest.main()
