from shared.logger_setup import get_logger
from shared.errors import DB_ERRORS, JSON_ERRORS
_log = get_logger("schedulers")

import asyncio
import importlib
import json
import os
import random
import time
import traceback
from typing import Any

from services.web_research import state_lock
from shared.runtime_hooks import (
    generate_reply_sync,
    get_last_spoken_char_key,
    send_webhook,
    speak_as,
)
from shared.config import (
    BANG_CHIEN_ROLE_ID,
    ACTIVE_HOUR_END,
    ACTIVE_HOUR_START,
    AUTOCHAT_DAY_MULTIPLIER,
    DAYCHAT_MAX_PER_CHAR,
    DAYCHAT_WINDOW_HOURS,
    AI_TEAM_CHANNEL_ID,
    ANNOUNCEMENT_CHANNEL_ID,
    HOLIDAY_CHANNEL_ID,
    GOSSIP_CHANNEL_ID,
    WATCH_CHANNEL_ID,
    GOSSIP_CHANNEL_NAME,
    HOLIDAY_STATE_FILE,
    REMINDER_STATE_FILE,
    get_characters_config,
    get_events_data,
)
from shared.runtime_hooks import (
    append_memory,
    cleanup_stale_unpinned_knowledge,
    format_relevant_knowledge,
    pick_topic,
    pop_unshared_gossip,
    search_historical_context,
)
from services.db_core import _DB_LOCK, _connect
from services.discord_sender import send_bot_log_throttled
from services.utils import get_vn_time_context, vn_now

BANGCHIEN_ACTIVE: bool = False
HOLIDAY_ACTIVE: bool = False
REMINDER_ACTIVE: bool = False
event_dispatch_lock = asyncio.Lock()
RECENT_AUTOCHAT_TOPICS: list[tuple[float, str]] = []
_RECENT_AUTOCHAT_TOPICS_LIMIT = 30
_RECENT_AUTOCHAT_LOOKUPS: list[str] = []
_AUTOCHAT_TAG = "[AUTOCHAT]"


def _pick_fresh_autochat_topic(window_sec: int = 7200) -> str:
    now_ts = time.time()
    try:
        safe_window = max(0.0, float(window_sec))
    except (TypeError, ValueError):
        safe_window = 7200.0
    cutoff_ts = now_ts - safe_window
    merged: dict[str, tuple[float, str]] = {}
    for ts, topic in RECENT_AUTOCHAT_TOPICS:
        if now_ts - float(ts) < safe_window and str(topic).strip():
            merged[str(topic).strip().lower()] = (float(ts), str(topic))
    db_ready = False
    try:
        with _DB_LOCK:
            with _connect() as conn:
                conn.execute("DELETE FROM autochat_recent_topics WHERE used_at < ?", (cutoff_ts,))
                rows = conn.execute(
                    "SELECT topic, used_at FROM autochat_recent_topics WHERE used_at >= ? "
                    "ORDER BY used_at DESC LIMIT ?",
                    (cutoff_ts, _RECENT_AUTOCHAT_TOPICS_LIMIT),
                ).fetchall()
                conn.commit()
        for row in rows:
            topic = str(row[0] or "").strip()
            if not topic:
                continue
            key = topic.lower()
            ts_val = float(row[1] or 0.0)
            prev = merged.get(key)
            if prev is None or ts_val >= prev[0]:
                merged[key] = (ts_val, topic)
        db_ready = True
    except DB_ERRORS as err:
        _log.info("%s", f"[AUTO_CHAT] Không đọc được autochat_recent_topics: {err}")
    ordered = sorted(merged.values(), key=lambda item: item[0])[-_RECENT_AUTOCHAT_TOPICS_LIMIT:]
    RECENT_AUTOCHAT_TOPICS[:] = ordered
    used = {t.strip().lower() for _, t in RECENT_AUTOCHAT_TOPICS}
    chosen = pick_topic()
    for _ in range(6):
        if chosen.strip().lower() not in used:
            break
        chosen = pick_topic()
    RECENT_AUTOCHAT_TOPICS.append((now_ts, chosen))
    if len(RECENT_AUTOCHAT_TOPICS) > _RECENT_AUTOCHAT_TOPICS_LIMIT:
        del RECENT_AUTOCHAT_TOPICS[:-_RECENT_AUTOCHAT_TOPICS_LIMIT]
    if db_ready:
        try:
            with _DB_LOCK:
                with _connect() as conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO autochat_recent_topics (topic, used_at) VALUES (?, ?)",
                        (chosen.strip(), now_ts),
                    )
                    conn.commit()
        except DB_ERRORS as err:
            _log.info("%s", f"[AUTO_CHAT] Không lưu được chủ đề autochat: {err}")
    return chosen


def _pick_random_lookup_snippet(max_lines: int = 12) -> tuple[str, str]:
    """Bốc một mục thật từ kho tra cứu local (không gọi API), tránh lặp các mục vừa dùng."""
    try:
        safe_lines = max(1, min(20, int(max_lines)))
    except (TypeError, ValueError):
        safe_lines = 12
    try:
        # Import trong hàm để services/ không tạo cạnh phụ thuộc tĩnh ngược lên core/.
        lookup_service = importlib.import_module("core.lookup_service")
        candidates: list[tuple[Any, str, str, str]] = []
        for category in lookup_service.map_categories():
            kind = str(getattr(category, "kind", "") or getattr(category, "key", ""))
            for map_name in lookup_service.list_map_names(kind):
                key = f"{kind}:{map_name}"
                if key not in _RECENT_AUTOCHAT_LOOKUPS:
                    candidates.append((category, kind, key, map_name))
        if not candidates:
            return "", ""
        random.shuffle(candidates)
        for category, kind, key, map_name in candidates:
            lines = lookup_service.folder_map_lines(kind, map_name, max_lines=safe_lines)
            snippet = "\n".join(str(line) for line in lines if str(line).strip()).strip()
            if not snippet:
                continue
            _RECENT_AUTOCHAT_LOOKUPS.append(key)
            if len(_RECENT_AUTOCHAT_LOOKUPS) > 20:
                del _RECENT_AUTOCHAT_LOOKUPS[:-20]
            return f"{category.label}: {map_name}", snippet
    except (KeyError, AttributeError, OSError, ValueError, TypeError) as err:
        _log.info("%s", f"[AUTO_CHAT] Bỏ qua kho tra cứu local: {err}")
    return "", ""

WEEKDAY_MAP_SHORT = {
    0: "mon",
    1: "tue",
    2: "wed",
    3: "thu",
    4: "fri",
    5: "sat",
    6: "sun",
}


def get_auto_chat_block_reason() -> str | None:
    if BANGCHIEN_ACTIVE:
        return "BANGCHIEN"
    if HOLIDAY_ACTIVE:
        return "HOLIDAY"
    if REMINDER_ACTIVE:
        return "REMINDER"
    return None


def is_auto_chat_blocked() -> bool:
    return get_auto_chat_block_reason() is not None


async def _wait_interval(total_sec: float, step_sec: float = 30.0) -> bool:
    """Ngủ đủ ``total_sec`` bất kể trạng thái auto-chat; chỉ thoát sớm khi task bị huỷ.

    Khác ``sleep_cancellable`` (trả ``False`` ngay khi bang chiến/lễ hội đang bật để tạm
    dừng auto-chat): vòng lặp bảo trì DB phải ngủ thật, nếu không sẽ quay vòng liên tục
    suốt thời gian sự kiện và chạy checkpoint/VACUUM liên tục dưới ``_DB_LOCK``.
    """
    rem = max(0.0, float(total_sec))
    step = max(1.0, float(step_sec))
    while rem > 0:
        chunk = min(step, rem)
        await asyncio.sleep(chunk)
        rem -= chunk
    return True


async def sleep_cancellable(total_sec: float, step_sec: float = 5.0) -> bool:
    rem = max(0.0, float(total_sec))
    step = max(1.0, float(step_sec))
    while rem > 0:
        if is_auto_chat_blocked():
            return False
        chunk = min(step, rem)
        await asyncio.sleep(chunk)
        rem -= chunk
    return not is_auto_chat_blocked()


def is_in_active_hours() -> bool:
    now = vn_now()
    mins = now.hour * 60 + now.minute
    start_m = int(ACTIVE_HOUR_START) * 60
    end_m = int(ACTIVE_HOUR_END) * 60
    if start_m <= end_m:
        return start_m <= mins <= end_m
    return mins >= start_m or mins <= end_m


async def _autochat_topic_knowledge(topic: str, stopwords: set[str]) -> str:
    archive = await asyncio.to_thread(search_historical_context, topic, stopwords)
    knowledge = await asyncio.to_thread(format_relevant_knowledge, topic, stopwords, 3)
    if archive:
        knowledge = f"{knowledge}\n[NGỮ CẢNH LỊCH SỬ CHỦ ĐỀ]\n{str(archive).strip()[:700]}".strip()
    return knowledge


async def _maybe_volley_after_turn(
    speaker_key: str,
    topic_hint: str,
    log_tag: str,
    knowledge_context: str = "",
    counts: dict[str, int] | None = None,
    max_per_char: int = 20,
) -> str | None:
    partner_key = "char_2" if speaker_key == "char_1" else "char_1"
    if isinstance(counts, dict) and counts.get(partner_key, 0) >= max_per_char:
        return None
    chars = get_characters_config()["characters"]
    self_name = chars[speaker_key]["name"]
    if random.random() >= 0.32:
        return None
    wait_volley = random.uniform(30.0, 300.0)
    if not await sleep_cancellable(wait_volley, step_sec=5.0):
        return None
    if is_auto_chat_blocked():
        return None
    if isinstance(counts, dict) and counts.get(partner_key, 0) >= max_per_char:
        return None
    ask_inst = (
        f"{_AUTOCHAT_TAG} {self_name} vừa nói về ({topic_hint}). Hãy trả lời tiếp hoặc hỏi vặn/trêu lại {self_name} "
        "ngay đúng ý vừa rồi trong 1 đoạn ngắn gọn (1-2 câu), không xuống dòng tách đoạn."
    )
    spoke = await speak_as(
        partner_key,
        ask_inst,
        is_guide=False,
        log_tag=log_tag,
        knowledge_context=knowledge_context,
        target_channel_id=AI_TEAM_CHANNEL_ID or WATCH_CHANNEL_ID,
    )
    if spoke:
        if isinstance(counts, dict):
            counts[partner_key] = counts.get(partner_key, 0) + 1
        return partner_key
    return None


async def auto_chat_loop(bot):
    await bot.wait_until_ready()
    batch_idx = 0
    opening_angle_idx = 0
    while not bot.is_closed():
        try:
            if is_auto_chat_blocked():
                await asyncio.sleep(5)
                continue
            if not is_in_active_hours():
                await asyncio.sleep(15)
                continue

            batch_idx += 1
            now = vn_now()
            end_of_day = now.replace(hour=min(23, int(ACTIVE_HOUR_END)), minute=0, second=0, microsecond=0)
            if int(ACTIVE_HOUR_END) >= 24:
                end_of_day = now.replace(hour=23, minute=59, second=59, microsecond=0)
            window_sec = max(1800.0, float(DAYCHAT_WINDOW_HOURS) * 3600.0)
            effective_duration = min(window_sec, max(60.0, (end_of_day - now).total_seconds()))
            deadline = time.time() + effective_duration

            cap_upper = max(1, int(DAYCHAT_MAX_PER_CHAR))
            cap_lower = min(cap_upper, max(1, int(round(cap_upper * 0.6))))
            batch_char_limit = random.randint(cap_lower, cap_upper)
            counts = {"char_1": 0, "char_2": 0}
            next_speaker = random.choice(["char_1", "char_2"])
            day_topic = await asyncio.to_thread(_pick_fresh_autochat_topic)

            cfg = get_characters_config()
            opening_angles = cfg.get("OPENING_ANGLES") or []
            stopwords = cfg["VN_STOPWORDS"]
            base_k = await _autochat_topic_knowledge(day_topic, stopwords)
            active_topic = day_topic
            active_knowledge = base_k
            active_topic_turns_left = 0

            while not bot.is_closed() and time.time() < deadline:
                if is_auto_chat_blocked() or not is_in_active_hours():
                    break
                cur_now = vn_now()
                if cur_now >= end_of_day:
                    break

                rem_map = {k: max(0, batch_char_limit - counts.get(k, 0)) for k in ("char_1", "char_2")}
                if sum(rem_map.values()) <= 0:
                    break

                if get_last_spoken_char_key() == next_speaker:
                    alt_key = "char_2" if next_speaker == "char_1" else "char_1"
                    if rem_map.get(alt_key, 0) > 0:
                        next_speaker = alt_key
                if rem_map.get(next_speaker, 0) <= 0:
                    next_speaker = "char_2" if next_speaker == "char_1" else "char_1"

                if rem_map.get(next_speaker, 0) > 0:
                    chars = get_characters_config()["characters"]
                    partner_key = "char_2" if next_speaker == "char_1" else "char_1"
                    partner_name = chars[partner_key]["name"]
                    turn_no = counts[next_speaker] + 1
                    if cur_now.hour < 9:
                        period_hint = "buổi sáng sớm (chào ngày mới, điểm danh, chuẩn bị hành trình/nhiệm vụ)"
                    elif cur_now.hour < 12:
                        period_hint = "buổi sáng (trao đổi mẹo game, phụ bản, rèn luyện, chuyện bang)"
                    elif cur_now.hour < 17:
                        period_hint = "buổi chiều (thư giãn, chia sẻ kinh nghiệm, khám phá map/sự kiện)"
                    else:
                        period_hint = "buổi tối (tụ họp cả nhà, bàn kế hoạch/sự kiện, tán gẫu nhẹ nhàng)"

                    time_summary = get_vn_time_context()["summary"]
                    is_new_topic_turn = False
                    if active_topic_turns_left > 0:
                        turn_k = active_knowledge
                        turn_topic = active_topic
                        prompt_inst = (
                            f"[{time_summary}] Đợt đối thoại (#{batch_idx}), lượt {turn_no}/{batch_char_limit}. "
                            f"Chủ đề đang nói: {active_topic} ({period_hint}). "
                            f"Hãy phản hồi trực tiếp đúng ý {partner_name} vừa nói (đồng tình hoặc trêu lại, "
                            f"thêm 1 mẹo nhỏ hoặc hỏi ngược 1 câu) xoay quanh đúng chủ đề '{active_topic}', "
                            "1 đoạn ngắn gọn (1-2 câu), không đổi sang chủ đề khác, không lặp ý."
                        )
                    else:
                        is_new_topic_turn = True
                        # Trước đây lọc hóng chuyện theo xác suất: if (WATCH_CHANNEL_ID and random.random() < 0.70);
                        # nay chỉ lấy khi hết mạch chủ đề và ưu tiên tin hóng thật nếu có.
                        gossip_items = await asyncio.to_thread(pop_unshared_gossip, 2)
                        if gossip_items:
                            g_fmt: list[str] = []
                            for g in gossip_items:
                                g_meta: list[str] = []
                                if g.get("ingame_name"):
                                    g_meta.append(f"Ingame: {g['ingame_name']}")
                                if g.get("sect"):
                                    g_meta.append(f"Phái: {g['sect']}")
                                if g.get("roles") and g["roles"] != "Thành viên":
                                    g_meta.append(f"Role: {g['roles']}")
                                meta_str = f" ({' | '.join(g_meta)})" if g_meta else ""
                                src_ch = g.get("source_channel") or GOSSIP_CHANNEL_NAME
                                g_fmt.append(f"- [{src_ch}] {g['speaker']}{meta_str}: \"{g['text']}\"")
                            g_lines = "\n".join(g_fmt)
                            src_label = gossip_items[-1].get("source_channel") or GOSSIP_CHANNEL_NAME
                            turn_k = f"[CHUYỆN VỪA HÓNG ĐƯỢC Ở KÊNH {src_label.upper()}]:\n{g_lines}\n\n{base_k}".strip()
                            turn_topic = f"chuyện vừa hóng ở {src_label}"
                            active_topic = turn_topic
                            active_knowledge = turn_k
                            prompt_inst = (
                                f"[{time_summary}] Bạn vừa ghé qua kênh {src_label} hóng chuyện và nghe được các chia sẻ trên (có kèm tên ingame đã khai báo và vai trò/lưu phái do bot Linh Lung gán). "
                                f"Hãy mang chuyện đó về kênh Tổ đội AI kể lại tự nhiên cho {partner_name} nghe và rủ {partner_name} bàn tán cùng (1 đoạn 1-2 câu, nhắc tên ingame hoặc vai trò nếu hợp lý)."
                            )
                        else:
                            lookup_label, lookup_snippet = ("", "")
                            if random.random() < 0.25:
                                lookup_label, lookup_snippet = await asyncio.to_thread(_pick_random_lookup_snippet)
                            if lookup_snippet:
                                turn_k = f"[DỮ LIỆU TRA CỨU THẬT — {lookup_label}]:\n{lookup_snippet}\n\n{base_k}".strip()
                                turn_topic = lookup_label
                                active_topic = lookup_label
                                active_knowledge = turn_k
                                prompt_inst = (
                                    f"[{time_summary}] Đợt đối thoại (#{batch_idx}), lượt {turn_no}/{batch_char_limit}. "
                                    f"Chủ đề nền: {day_topic} ({period_hint}). Bạn vừa xem ghi chép thật ở {lookup_label}; "
                                    f"hãy chuyển ý mềm (ví dụ: 'nhân tiện nói chuyện đó...') sang một chi tiết đáng chú ý "
                                    f"(tên mục/map, và chỉ nhắc tọa độ (x, y) khi thật sự hợp ngữ cảnh, không ép nhét tọa độ ở mọi lượt) "
                                    f"rồi bàn tán tự nhiên với {partner_name}, 1 đoạn 1-2 câu, không liệt kê dài, không hướng dẫn từng bước."
                                )
                            else:
                                day_topic = await asyncio.to_thread(_pick_fresh_autochat_topic)
                                base_k = await _autochat_topic_knowledge(day_topic, stopwords)
                                turn_k = base_k
                                turn_topic = day_topic
                                active_topic = day_topic
                                active_knowledge = turn_k
                                prompt_inst = (
                                    f"[{time_summary}] Đợt đối thoại (#{batch_idx}), lượt {turn_no}/{batch_char_limit}. "
                                    f"Chủ đề: {day_topic} ({period_hint}). Hãy đối đáp tự nhiên với {partner_name}, 1 đoạn ngắn gọn (1-2 câu), không lặp ý."
                                )
                        active_topic_turns_left = random.randint(3, 4)
                    if is_new_topic_turn and opening_angles:
                        angle = opening_angles[opening_angle_idx % len(opening_angles)]
                        opening_angle_idx += 1
                        prompt_inst += f"\nGóc mở đầu gợi ý (tự nhiên, không chép nguyên văn): {angle}"
                    prompt_inst = f"{_AUTOCHAT_TAG} {prompt_inst}"
                    spoke = await speak_as(
                        next_speaker,
                        prompt_inst,
                        is_guide=False,
                        log_tag="AUTOCHAT_DAY",
                        knowledge_context=turn_k,
                        target_channel_id=AI_TEAM_CHANNEL_ID or WATCH_CHANNEL_ID,
                    )
                    if spoke:
                        counts[next_speaker] += 1
                        if active_topic_turns_left > 0:
                            active_topic_turns_left -= 1
                        volley_spk = await _maybe_volley_after_turn(
                            next_speaker,
                            turn_topic,
                            "AUTOCHAT_DAY",
                            turn_k,
                            counts=counts,
                            max_per_char=batch_char_limit,
                        )
                        last_turn_spk = volley_spk or next_speaker
                        next_speaker = "char_2" if last_turn_spk == "char_1" else "char_1"

                left_turns = sum(max(0, batch_char_limit - counts.get(k, 0)) for k in ("char_1", "char_2"))
                if left_turns <= 0:
                    break
                secs_left = max(60.0, deadline - time.time())
                day_mult = float(AUTOCHAT_DAY_MULTIPLIER) if float(AUTOCHAT_DAY_MULTIPLIER) > 0 else 1.0
                even_gap = (secs_left / max(1, left_turns)) / day_mult
                rand_15m = random.uniform(180.0, 900.0)
                sleep_sec = min(900.0, max(rand_15m, min(900.0, even_gap * random.uniform(0.85, 1.15))))
                sleep_sec = min(sleep_sec, max(1.0, deadline - time.time()))
                if sleep_sec <= 1.0:
                    break
                if not await sleep_cancellable(sleep_sec, step_sec=5.0):
                    break

            if vn_now() < end_of_day and is_in_active_hours() and not is_auto_chat_blocked():
                rem_batch_wait = max(60.0, min(deadline - time.time(), (end_of_day - vn_now()).total_seconds()))
                if rem_batch_wait > 1.0:
                    await sleep_cancellable(rem_batch_wait, step_sec=5.0)
        except Exception as e:
            _log.info("%s", f'[AUTO_CHAT] Lỗi vòng lặp tự đối thoại: {e}')
            traceback.print_exc()
            await asyncio.sleep(30)


async def bangchien_schedule_loop(bot):
    global BANGCHIEN_ACTIVE
    await bot.wait_until_ready()
    last_triggered_date = ""
    while not bot.is_closed():
        try:
            ev_cfg = get_events_data().get("bangchien", {})
            bc_role_id = int(ev_cfg.get("role_id", BANG_CHIEN_ROLE_ID))
            bc_weekday = int(ev_cfg.get("weekday", 5))
            bc_hour = int(ev_cfg.get("start_hour", 19))
            bc_min = int(ev_cfg.get("start_minute", 55))
            bc_dur = int(ev_cfg.get("chat_duration_sec", 300))

            now = vn_now()
            today_str = now.strftime("%Y-%m-%d")
            if (
                now.weekday() == bc_weekday
                and now.hour == bc_hour
                and now.minute == bc_min
                and last_triggered_date != today_str
            ):
                last_triggered_date = today_str
                async with event_dispatch_lock:
                    BANGCHIEN_ACTIVE = True
                    try:
                        chars = get_characters_config()["characters"]
                        stopwords = get_characters_config()["VN_STOPWORDS"]
                        role_mention = f"<@&{bc_role_id}>" if bc_role_id else ""
                        starter = random.choice(["char_1", "char_2"])
                        other = "char_2" if starter == "char_1" else "char_1"
                        k_ctx = await asyncio.to_thread(
                            format_relevant_knowledge, "bang chiến 20h thứ bảy linh lung", stopwords, 4
                        )
                        open_inst = (
                            f"Hôm nay là Thứ Bảy, sắp tới giờ 20h bang chiến. "
                            f"Hãy mở đầu gọi {role_mention} vào chuẩn bị đội hình, điểm danh, kiểm tra trang bị/nội công "
                            f"và rủ {chars[other]['name']} bắt đầu tán gẫu sôi nổi về bang chiến."
                        )
                        try:
                            opening_msg = await asyncio.to_thread(
                                generate_reply_sync, starter, open_inst, False, "", k_ctx, "", None
                            )
                        except Exception:
                            opening_msg = (
                                f"Sắp tới giờ 20h bang chiến rồi! Cả nhà {role_mention} "
                                "vào điểm danh, chỉnh đội hình và chuẩn bị xuất trận nhé!"
                            )

                        if role_mention and role_mention not in opening_msg:
                            opening_msg = f"{role_mention} {opening_msg}"

                        sent = await send_webhook(
                            starter,
                            opening_msg,
                            mention_role_ids=[bc_role_id] if bc_role_id else None,
                            target_channel_id=AI_TEAM_CHANNEL_ID or WATCH_CHANNEL_ID,
                        )
                        if sent:
                            async with state_lock:
                                await asyncio.to_thread(append_memory, chars[starter]["name"], opening_msg, "BANGCHIEN")

                        deadline = time.time() + bc_dur
                        turn_speaker = other
                        while not bot.is_closed() and time.time() < deadline:
                            partner = chars[starter if turn_speaker == other else other]["name"]
                            chat_inst = (
                                f"Đang trong 5 phút tán gẫu khởi động trước giờ bang chiến 20h của bang Linh Lung. "
                                f"Hãy đối đáp tự nhiên với {partner} về chiến thuật bang chiến, phân chia tổ đội, "
                                f"sĩ khí cả bang, mẹo giao tranh hoặc kỷ niệm bang chiến. Ngắn gọn, hào hứng."
                            )
                            k_turn = await asyncio.to_thread(
                                format_relevant_knowledge, "bang chiến chiến thuật tổ đội", stopwords, 3
                            )
                            await speak_as(
                                turn_speaker,
                                chat_inst,
                                is_guide=False,
                                log_tag="BANGCHIEN_CHAT",
                                knowledge_context=k_turn,
                                target_channel_id=AI_TEAM_CHANNEL_ID or WATCH_CHANNEL_ID,
                            )
                            turn_speaker = starter if turn_speaker == other else other
                            rem = deadline - time.time()
                            if rem <= 1:
                                break
                            await asyncio.sleep(min(random.randint(25, 45), rem))
                    finally:
                        BANGCHIEN_ACTIVE = False
        except Exception as e:
            msg_e = f"[BANGCHIEN] Lỗi vòng lặp lịch bang chiến: {e}"
            _log.info("%s", msg_e)
            traceback.print_exc()
            await send_bot_log_throttled("loop_bangchien", f"⚠️ {msg_e}", cooldown_sec=60.0)
        await asyncio.sleep(15)


def _load_json_set_sync(filepath: str) -> set[str]:
    if not os.path.exists(filepath):
        return set()
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)
        return set(str(x) for x in data) if isinstance(data, list) else set()
    except JSON_ERRORS:
        return set()


def _save_json_set_sync(filepath: str, items: set[str]) -> None:
    tmp_path = f"{filepath}.tmp"
    try:
        os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(sorted(items), f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, filepath)
    except (OSError, TypeError, ValueError) as e:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                _log.debug("Không xoá được file trạng thái tạm %s", tmp_path, exc_info=True)
        _log.warning("[STATE-FILE] Lỗi lưu %s: %s", filepath, e)


async def holiday_greeting_loop(bot):
    global HOLIDAY_ACTIVE
    await bot.wait_until_ready()
    sent_ids = await asyncio.to_thread(_load_json_set_sync, HOLIDAY_STATE_FILE)
    while not bot.is_closed():
        try:
            ev_data = get_events_data()
            holiday_events = ev_data.get("HOLIDAY_EVENTS") or []
            role_id = int(ev_data.get("holiday_greeting_role_id", BANG_CHIEN_ROLE_ID))
            holiday_ch_id = int(ev_data.get("holiday_channel_id") or HOLIDAY_CHANNEL_ID or WATCH_CHANNEL_ID or 0)
            active_dur = int(ev_data.get("holiday_active_duration_sec", 120))
            chars = get_characters_config()["characters"]

            now_str = vn_now().strftime("%Y-%m-%d %H:%M")
            for ev in holiday_events:
                eid = str(ev.get("id", "")).strip()
                target_dt = str(ev.get("at", "")).strip()
                delay_sec = max(1, int(ev.get("delay_sec", 6)))
                should_mention = bool(ev.get("mention_role", True))
                msgs = ev.get("messages") or []
                if not eid or not target_dt or not msgs or eid in sent_ids:
                    continue
                if now_str >= target_dt:
                    async with event_dispatch_lock:
                        HOLIDAY_ACTIVE = True
                        try:
                            sent_any = False
                            role_tag = f"<@&{role_id}>" if (should_mention and role_id) else ""
                            role_ids = [role_id] if (should_mention and role_id) else None
                            for idx, entry in enumerate(msgs):
                                if not isinstance(entry, (list, tuple)) or len(entry) < 2:
                                    continue
                                ck, txt = str(entry[0]).strip(), str(entry[1]).strip()
                                if ck not in chars or not txt:
                                    continue
                                if idx > 0:
                                    await asyncio.sleep(delay_sec)
                                final_txt = (
                                    f"{role_tag} {txt}".strip()
                                    if (idx == 0 and role_tag and role_tag not in txt)
                                    else txt
                                )
                                ok = await send_webhook(ck, final_txt, mention_role_ids=role_ids if idx == 0 else None, target_channel_id=holiday_ch_id or HOLIDAY_CHANNEL_ID or WATCH_CHANNEL_ID)
                                if ok:
                                    sent_any = True
                                    async with state_lock:
                                        await asyncio.to_thread(append_memory, chars[ck]["name"], final_txt, "HOLIDAY")
                            if sent_any:
                                sent_ids.add(eid)
                                await asyncio.to_thread(_save_json_set_sync, HOLIDAY_STATE_FILE, sent_ids)
                            if active_dur > 0:
                                await asyncio.sleep(active_dur)
                        finally:
                            HOLIDAY_ACTIVE = False
        except Exception as e:
            msg_e = f"[HOLIDAY] Lỗi vòng lặp lễ Tết: {e}"
            _log.info("%s", msg_e)
            await send_bot_log_throttled("loop_holiday", f"⚠️ {msg_e}", cooldown_sec=60.0)
        await asyncio.sleep(20)


def _is_reminder_due_now(ev: dict, now, grace_minutes: int = 5) -> bool:
    at_str = str(ev.get("at", "")).strip()
    if not at_str or ":" not in at_str:
        return False
    try:
        hh_s, mm_s = at_str.split(":", 1)
        target_min = int(hh_s) * 60 + int(mm_s)
    except ValueError:
        return False
    cur_min = now.hour * 60 + now.minute
    grace = max(0, int(grace_minutes))
    if not (0 <= cur_min - target_min <= grace):
        return False
    today_iso = now.strftime("%Y-%m-%d")
    dates = ev.get("dates")
    if isinstance(dates, (list, tuple, set)) and dates:
        return today_iso in {str(d).strip() for d in dates}
    days = ev.get("days")
    if isinstance(days, (list, tuple, set)) and days:
        short_day = WEEKDAY_MAP_SHORT.get(now.weekday(), "")
        return short_day in {str(d).strip().lower() for d in days}
    return True


def _reminder_target_channel(ev: dict) -> int:
    """Kênh đích của một sự kiện nhắc lịch.

    Ưu tiên ``channel_id`` khai báo riêng trong sự kiện (ví dụ Giải Đấu Bang Hội nhắc
    ở Chat chung); mọi sự kiện khác — và auto_chat — giữ nguyên ``AI_TEAM_CHANNEL_ID``
    (fallback ``WATCH_CHANNEL_ID`` khi chưa cấu hình AI team).
    """
    try:
        explicit = int(ev.get("channel_id") or 0)
    except (TypeError, ValueError):
        explicit = 0
    return explicit or (AI_TEAM_CHANNEL_ID or WATCH_CHANNEL_ID)


def _reminder_chat_channel(ev: dict) -> int:
    """Kênh cho các lượt trò chuyện nối tiếp của sự kiện (mặc định: kênh AI team).

    Chỉ thông báo + tag vai trò mới đi theo ``channel_id``; hội thoại của nhân vật vẫn
    ở kênh AI team để không làm loãng kênh chung (có thể override bằng
    ``chat_channel_id`` nếu một sự kiện thật sự cần).
    """
    try:
        explicit = int(ev.get("chat_channel_id") or 0)
    except (TypeError, ValueError):
        explicit = 0
    return explicit or (AI_TEAM_CHANNEL_ID or WATCH_CHANNEL_ID)


async def guild_reminder_loop(bot):
    global REMINDER_ACTIVE
    await bot.wait_until_ready()
    sent_keys = await asyncio.to_thread(_load_json_set_sync, REMINDER_STATE_FILE)
    last_cleanup_ts = 0.0
    while not bot.is_closed():
        try:
            now_ts = time.time()
            if now_ts - last_cleanup_ts >= 21600.0:
                last_cleanup_ts = now_ts
                try:
                    removed = await asyncio.to_thread(cleanup_stale_unpinned_knowledge, 21)
                    if removed:
                        _log.info("%s", f'[KNOWLEDGE-CLEANUP] Đã dọn {removed} mục tri thức cũ không ghim.')
                except DB_ERRORS as ce:
                    _log.info("%s", f'[KNOWLEDGE-CLEANUP] Lỗi dọn tri thức cũ: {ce}')
            ev_data = get_events_data()
            reminder_events = ev_data.get("GUILD_REMINDER_EVENTS") or []
            default_role_id = int(
                ev_data.get("bangchien", {}).get("role_id", ev_data.get("holiday_greeting_role_id", BANG_CHIEN_ROLE_ID))
            )
            rem_dur = int(ev_data.get("reminder_active_duration_sec", 30))
            rem_grace = max(0, int(ev_data.get("reminder_grace_minutes", 5)))
            chars = get_characters_config()["characters"]
            stopwords = get_characters_config()["VN_STOPWORDS"]

            now = vn_now()
            today_iso = now.strftime("%Y-%m-%d")
            for ev in reminder_events:
                if not isinstance(ev, dict):
                    continue
                eid = str(ev.get("id", "")).strip()
                at_str = str(ev.get("at", "")).strip()
                if not eid or not at_str:
                    continue
                target_ch = _reminder_target_channel(ev)
                chat_ch = _reminder_chat_channel(ev)
                occurrence_key = f"{today_iso}_{eid}_{at_str}"
                if occurrence_key in sent_keys:
                    continue
                if not _is_reminder_due_now(ev, now, grace_minutes=rem_grace):
                    continue

                async with event_dispatch_lock:
                    REMINDER_ACTIVE = True
                    try:
                        delay_sec = max(1, int(ev.get("delay_sec", 6)))
                        should_mention = bool(ev.get("mention_role", True))
                        mention_once = bool(ev.get("mention_once", True))
                        role_id = int(ev.get("role_id") or default_role_id)
                        role_tag = f"<@&{role_id}>" if (should_mention and role_id) else ""
                        role_ids = [role_id] if (should_mention and role_id) else None

                        msgs = ev.get("messages") or []
                        sent_any = False
                        mentioned_already = False

                        for idx, entry in enumerate(msgs):
                            if not isinstance(entry, (list, tuple)) or len(entry) < 2:
                                continue
                            ck, txt = str(entry[0]).strip(), str(entry[1]).strip()
                            if ck not in chars or not txt:
                                continue
                            if idx > 0:
                                await asyncio.sleep(delay_sec)

                            include_mention = bool(role_tag and (not mention_once or not mentioned_already))
                            final_txt = txt
                            if include_mention and role_tag not in final_txt:
                                final_txt = f"{role_tag} {final_txt}".strip()
                            if not include_mention and role_tag:
                                final_txt = final_txt.replace(role_tag, "").strip()

                            ok = await send_webhook(
                                ck,
                                final_txt,
                                mention_role_ids=role_ids if include_mention else None,
                                target_channel_id=target_ch,
                            )
                            if ok:
                                sent_any = True
                                if include_mention:
                                    mentioned_already = True
                                async with state_lock:
                                    await asyncio.to_thread(append_memory, chars[ck]["name"], final_txt, "REMINDER")

                        free_turns = max(0, int(ev.get("free_chat_turns", 0) or 0))
                        free_delay = max(3, int(ev.get("free_chat_delay_sec", 12) or 12))
                        free_topic = str(ev.get("free_chat_topic", "")).strip()
                        if sent_any and free_turns > 0:
                            turn_ck = "char_1"
                            k_ev = await asyncio.to_thread(
                                format_relevant_knowledge, free_topic or eid, stopwords, 3
                            )
                            for _ in range(free_turns):
                                if bot.is_closed():
                                    break
                                await asyncio.sleep(free_delay)
                                partner_name = chars["char_2" if turn_ck == "char_1" else "char_1"]["name"]
                                inst = (
                                    f"[{get_vn_time_context()['summary']}] Đang trong phần trao đổi nối tiếp sự kiện bang Linh Lung: "
                                    f"{free_topic or eid}. Hãy đối đáp tự nhiên với {partner_name}, ngắn gọn, đúng tính cách nhân vật."
                                )
                                spoke = await speak_as(
                                    turn_ck,
                                    inst,
                                    is_guide=False,
                                    log_tag="REMINDER_CHAT",
                                    knowledge_context=k_ev,
                                    target_channel_id=chat_ch,
                                )
                                if spoke:
                                    sent_any = True
                                turn_ck = "char_2" if turn_ck == "char_1" else "char_1"

                        if sent_any:
                            sent_keys.add(occurrence_key)
                            await asyncio.to_thread(_save_json_set_sync, REMINDER_STATE_FILE, sent_keys)
                        else:
                            await send_bot_log_throttled(
                                f"rem_fail_{occurrence_key}",
                                f"⚠️ [REMINDER] Không gửi được sự kiện `{eid}` lúc `{at_str}` vào kênh `{target_ch}`.",
                                cooldown_sec=60.0,
                            )

                        if rem_dur > 0:
                            await asyncio.sleep(rem_dur)
                    finally:
                        REMINDER_ACTIVE = False
        except Exception as e:
            msg_e = f"[REMINDER] Lỗi vòng lặp nhắc lịch bang: {e}"
            _log.info("%s", msg_e)
            traceback.print_exc()
            await send_bot_log_throttled("loop_reminder", f"⚠️ {msg_e}", cooldown_sec=60.0)
        await asyncio.sleep(15)


#: Nhịp thu hồi dung lượng SQLite (VACUUM) — nặng hơn checkpoint nên chạy 24 giờ/lần.
AUTO_VACUUM_INTERVAL_SEC = 24 * 3600.0
#: Chờ một khoảng sau khi bot sẵn sàng trước lượt VACUUM đầu tiên (để kịp sao lưu/chỉnh tay).
AUTO_VACUUM_FIRST_DELAY_SEC = 600.0


async def wal_maintenance_loop(bot, interval_sec: float = 21600.0):
    """Định kỳ chạy PRAGMA wal_checkpoint(PASSIVE) và thu hồi dung lượng DB (auto VACUUM)."""
    from services.db_core import get_db_space_stats, run_auto_maintenance_vacuum, run_wal_checkpoint
    await bot.wait_until_ready()
    next_vacuum_ts = time.time() + AUTO_VACUUM_FIRST_DELAY_SEC
    while not bot.is_closed():
        try:
            busy, log_frames, ckpt_frames = await asyncio.to_thread(run_wal_checkpoint, "PASSIVE")
            _log.info("[WAL-MAINT] checkpoint PASSIVE busy=%s log=%s ckpt=%s", busy, log_frames, ckpt_frames)
        except DB_ERRORS as exc:
            _log.warning("[WAL-MAINT] Lỗi checkpoint định kỳ: %s", exc)
        now_ts = time.time()
        if now_ts >= next_vacuum_ts:
            next_vacuum_ts = now_ts + AUTO_VACUUM_INTERVAL_SEC
            try:
                space = await asyncio.to_thread(get_db_space_stats)
                result = await asyncio.to_thread(run_auto_maintenance_vacuum)
                _log.info(
                    "[VACUUM-MAINT] Kết quả=%s | page_count=%s freelist=%s ratio=%s auto_vacuum=%s",
                    result,
                    space.get("page_count"),
                    space.get("freelist_count"),
                    space.get("freelist_ratio"),
                    space.get("auto_vacuum"),
                )
            except DB_ERRORS as exc:
                _log.warning("[VACUUM-MAINT] Lỗi thu hồi dung lượng DB: %s", exc)
        # KHÔNG dùng sleep_cancellable ở đây: hàm đó trả False ngay khi bang chiến/lễ hội
        # đang bật (nghĩa là "tạm dừng auto-chat"), nên vòng lặp 6 giờ sẽ quay vòng liên
        # tục trong suốt sự kiện, chạy checkpoint + VACUUM liên tục và giữ _DB_LOCK.
        if not await _wait_interval(interval_sec):
            break
