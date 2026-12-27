"""Xử lý luồng sự kiện on_message tách từ core/bot.py.

Pipeline được chia thành các chặng < 100 dòng:
  1. `_should_ignore` / `_route_by_channel` — lọc bot & định tuyến kênh chuyên biệt.
  2. `_channel_flags` / `_enter_special_channels` — cờ kênh, hóng chuyện, lưu phái.
  3. `_gather_media` — gom nội dung, ảnh, sticker, GIF.
  4. `_handle_commands_stage` — lệnh admin/tra cứu + hồ sơ thành viên.
  5. `_build_prompt_context` — ngữ cảnh AI (tri thức, lịch sử, tiền tố chỉ dẫn).
  6. `_respond` — trả lời khi được gọi tên / danh sách Băng Quỳnh / bắt nhịp ngẫu nhiên.
"""
from __future__ import annotations

from typing import Any

_ENV_NAMES = (
    'ADMIN_CMD_CHANNEL_ID', 'AI_TEAM_CHANNEL_ID', 'ANNOUNCEMENT_CHANNEL_ID', 'BOT_LOG_CHANNEL_ID',
    'GOSSIP_CHANNEL_ID', 'HALL_OF_FAME_CHANNEL_ID', 'LIBRARY_CHANNEL_ID', 'MAX_KNOWLEDGE_ITEMS',
    'MEDIA_CONTRIB_CHANNEL_ID', 'REGISTER_CHANNEL_ID', 'RULES_CHANNEL_ID', 'SECT_CHANNEL_ID',
    'WATCH_CHANNEL_ID', '_GUIDE_AUTHOR_COOLDOWN', '_MANAGED_BOT_IDS', '_extract_reply_context',
    '_handle_media_contribution', '_handle_register_message', '_handle_rules_or_announcement',
    '_handle_sect_message', '_is_admin_or_lookup_cmd_text', '_is_deep_game_question',
    '_is_history_lookup_needed', '_is_register_channel', '_maybe_react_to_message',
    '_resolve_mentioned_characters', '_run_sync_baodanh', '_should_catch_random_chat',
    '_spawn_bot_task', 'analyze_visual_cues', 'append_memory', 'asyncio',
    'auto_discover_knowledge_if_missing', 'collect_image_attachments',
    'describe_images_with_gemini_sync', 'extract_gif_urls_from_message', 'extract_links_context',
    'fetch_sticker_and_gif_bytes', 'format_member_roles_str', 'format_relevant_knowledge',
    'get_characters_config', 'get_member_profile_by_id', 'get_member_roles',
    'get_recent_gossip_context', 'handle_admin_commands', 'handle_economy_command',
    'handle_lookup_commands', 'has_admin_sync_permission', 'has_exact_quest_match',
    'has_specific_knowledge_match', 'is_web_search_allowed', 'learn_from_message_bg',
    'list_knowledge', 'process_hall_of_fame_activity', 'random', 'record_gossip_message',
    'resolve_called_characters', 'search_historical_context', 'search_ky_ngo_context',
    'search_nhan_gian_context', 'send_webhook', 'should_attempt_learning', 'speak_as',
    'state_lock', 'time', 'upsert_member_profile',
)


def _load_env(bot_mod: Any) -> dict[str, Any]:
    return {name: getattr(bot_mod, name) for name in _ENV_NAMES}


def _should_ignore(env: dict[str, Any], bot: Any, message: Any, is_primary: bool) -> bool:
    return (
        not is_primary
        or getattr(message.author, "bot", False)
        or message.author.id == bot.user.id
        or message.author.id in env['_MANAGED_BOT_IDS']
        or message.webhook_id is not None
    )


async def _route_by_channel(env: dict[str, Any], message: Any, handle_commands: bool) -> bool:
    """Trả True nếu tin nhắn thuộc kênh chuyên biệt (đã xử lý hoặc bỏ qua)."""
    ch_id = message.channel.id
    if env['BOT_LOG_CHANNEL_ID'] and ch_id == env['BOT_LOG_CHANNEL_ID']:
        return True
    if env['MEDIA_CONTRIB_CHANNEL_ID'] and ch_id == env['MEDIA_CONTRIB_CHANNEL_ID']:
        await env['_handle_media_contribution'](message)
        return True
    if env['RULES_CHANNEL_ID'] and ch_id == env['RULES_CHANNEL_ID']:
        await env['_handle_rules_or_announcement'](message, channel_kind="rules")
        return True
    if env['ANNOUNCEMENT_CHANNEL_ID'] and ch_id == env['ANNOUNCEMENT_CHANNEL_ID']:
        await env['_handle_rules_or_announcement'](message, channel_kind="announcement")
        return True
    if env['_is_register_channel'](message.channel):
        low_reg = (message.content or "").strip().lower()
        if low_reg == "ssyncbaodanh":
            if handle_commands and env['has_admin_sync_permission'](message.author):
                await env['_run_sync_baodanh'](message)
            return True
        await env['_handle_register_message'](message, is_edit=False)
        return True
    if env['HALL_OF_FAME_CHANNEL_ID'] and ch_id == env['HALL_OF_FAME_CHANNEL_ID']:
        return True
    return False


def _channel_flags(env: dict[str, Any], message: Any) -> dict[str, bool]:
    parent_id = getattr(message.channel, "parent_id", 0) or 0
    ch_id = message.channel.id
    return {
        "is_admin_cmd_channel": bool(env['ADMIN_CMD_CHANNEL_ID'] and ch_id == env['ADMIN_CMD_CHANNEL_ID']),
        "is_library_channel": bool(env['LIBRARY_CHANNEL_ID'] and (ch_id == env['LIBRARY_CHANNEL_ID'] or parent_id == env['LIBRARY_CHANNEL_ID'])),
        "is_sect_channel": bool(env['SECT_CHANNEL_ID'] and ch_id == env['SECT_CHANNEL_ID']),
        "is_gossip_channel": bool(env['GOSSIP_CHANNEL_ID'] and ch_id == env['GOSSIP_CHANNEL_ID']),
        "is_main_chat": bool(env['WATCH_CHANNEL_ID'] and ch_id == env['WATCH_CHANNEL_ID']),
        "is_ai_team_channel": bool(env['AI_TEAM_CHANNEL_ID'] and ch_id == env['AI_TEAM_CHANNEL_ID']),
    }


async def _enter_special_channels(env: dict[str, Any], message: Any, flags: dict[str, bool], handle_commands: bool) -> tuple[bool, str]:
    """Xử lý HOF / hóng chuyện / lưu phái. Trả (allowed_chat, content)."""
    is_main_chat = flags["is_main_chat"]
    if handle_commands and is_main_chat:
        env['_spawn_bot_task'](env['process_hall_of_fame_activity'](message, env["_bot"]))
    if flags["is_gossip_channel"]:
        raw_txt = (message.content or "").strip()
        if handle_commands:
            await env['handle_economy_command'](message, raw_txt, raw_txt.lower())
        return False, ""
    if flags["is_sect_channel"]:
        await env['_handle_sect_message'](message)

    # Jessica & Mị Tỷ CHỈ trò chuyện tại Tổ đội AI và hóng chuyện im lặng tại Chat chung.
    allowed_chat = is_main_chat or flags["is_ai_team_channel"]
    return allowed_chat, (message.content or "").strip()


async def _gather_media(ctx: dict[str, Any]) -> bool:
    """Gom ảnh/sticker/GIF; trả False nếu tin nhắn không có gì để xử lý."""
    env = ctx["env"]
    message = ctx["message"]
    content = ctx["content"]
    ctx["image_attachments"] = await env['collect_image_attachments'](message)
    sticker_items = getattr(message, "stickers", None) or []
    ctx["sticker_names"] = [str(getattr(st, "name", "") or "").strip() for st in sticker_items if getattr(st, "name", "")]
    ctx["gif_urls"] = env['extract_gif_urls_from_message'](message)
    ctx["all_visual_imgs"] = await env['fetch_sticker_and_gif_bytes'](message, ctx["image_attachments"], ctx["gif_urls"])
    if not content and not ctx["all_visual_imgs"] and not ctx["sticker_names"]:
        return False
    return True


async def _handle_commands_stage(ctx: dict[str, Any]) -> bool:
    """Lệnh admin/tra cứu + hồ sơ thành viên. Trả True nếu dừng pipeline."""
    env = ctx["env"]
    message = ctx["message"]
    content = ctx["content"]
    low_cmd = content.lower()
    handle_commands = ctx["handle_commands"]

    if handle_commands:
        if await env['handle_admin_commands'](message, content, low_cmd):
            return True
    elif env['_is_admin_or_lookup_cmd_text'](content):
        return True

    reply_ctx, replied_char, ref_user = await env['_extract_reply_context'](message)
    ctx["reply_ctx"], ctx["replied_char"], ctx["ref_user"] = reply_ctx, replied_char, ref_user

    if handle_commands:
        if await env['handle_lookup_commands'](message, content, low_cmd, ctx["bot"], ref_user):
            return True

    if ctx["flags"]["is_admin_cmd_channel"]:
        return True

    sender = getattr(message.author, "display_name", None) or message.author.name
    roles_str = env['format_member_roles_str'](env['get_member_roles'](message.author))
    await env['asyncio'].to_thread(env['upsert_member_profile'], sender, str(message.author.id), roles_str)
    prof = await env['asyncio'].to_thread(env['get_member_profile_by_id'], str(message.author.id))
    ctx["sender"], ctx["roles_str"] = sender, roles_str
    ctx["ingame_name"] = str((prof or {}).get("ingame_name") or "").strip()
    ctx["sect_name"] = str((prof or {}).get("sect") or "").strip()
    if message.channel.id in (env['AI_TEAM_CHANNEL_ID'], env['MEDIA_CONTRIB_CHANNEL_ID'], env['REGISTER_CHANNEL_ID']):
        env['_spawn_bot_task'](env['_maybe_react_to_message'](message, content))
    return False


def _build_role_context(ctx: dict[str, Any]) -> None:
    env = ctx["env"]
    message = ctx["message"]
    roles_str = ctx["roles_str"]
    ingame_name = ctx["ingame_name"]
    sect_name = ctx["sect_name"]
    ign_part = f" | Ingame đã khai báo: {ingame_name}" if ingame_name else ""
    sect_part = f" | Lưu phái: {sect_name}" if sect_name and sect_name.lower() not in roles_str.lower() else ""
    ctx["role_ctx"] = f" [Role Discord của '{ctx['sender']}': {roles_str}{sect_part}{ign_part}]"
    mentioned_keys, clean_mention_txt = env['_resolve_mentioned_characters'](ctx["content"], message)
    text_called_keys = env['resolve_called_characters'](ctx["content"])
    ctx["clean_mention_txt"] = clean_mention_txt
    ctx["called_keys"] = list(dict.fromkeys(mentioned_keys + text_called_keys)) or ([ctx["replied_char"]] if ctx["replied_char"] else [])


async def _build_media_context(ctx: dict[str, Any]) -> None:
    env = ctx["env"]
    content = ctx["content"]
    image_attachments, sticker_names, gif_urls = ctx["image_attachments"], ctx["sticker_names"], ctx["gif_urls"]
    all_visual_imgs = ctx["all_visual_imgs"]

    vis_cues = env['analyze_visual_cues'](content, gif_urls=gif_urls, has_image_att=bool(image_attachments))
    links_ctx = await env['extract_links_context'](content) if content else ""
    image_summary = (
        await env['asyncio'].to_thread(env['describe_images_with_gemini_sync'], all_visual_imgs, content)
        if all_visual_imgs
        else ""
    )
    media_parts = []
    if image_summary:
        img_names = ", ".join(x["filename"] for x in all_visual_imgs)
        media_parts.append(f"[Nội dung đọc được từ {len(all_visual_imgs)} khung hình/ảnh ({img_names})]:\n{image_summary}")
    if sticker_names:
        st_joined = ", ".join(sticker_names)
        if not any(st_joined in p for p in media_parts):
            media_parts.append(f"[Sticker gửi kèm: {st_joined}]")
    if vis_cues.get("has_emoji"):
        emo_list = ", ".join(vis_cues.get("emojis", [])[:8])
        emo_moods = ", ".join(vis_cues.get("moods", [])[:6])
        emo_desc = f" ({emo_moods})" if emo_moods else ""
        media_parts.append(f"[Biểu cảm trong tin nhắn: {emo_list}{emo_desc}]")
    if links_ctx:
        media_parts.extend(_clean_link_blocks(links_ctx))

    ctx["vis_cues"] = vis_cues
    ctx["links_ctx"] = links_ctx
    ctx["image_summary"] = image_summary
    ctx["media_ctx"] = "\n\n".join(media_parts)
    ctx["display_msg"] = ctx["clean_mention_txt"] or content or (
        f"[Gửi sticker: {', '.join(sticker_names)}]"
        if sticker_names and not image_attachments
        else (
            f"[Gửi {len(image_attachments)} hình ảnh tài liệu]"
            + (f" + sticker: {', '.join(sticker_names)}" if sticker_names else "")
        )
    )


def _clean_link_blocks(links_ctx: str) -> list[str]:
    blocks = [
        blk.strip()
        for blk in links_ctx.split("\n\n")
        if blk.strip()
        and not any(
            err_tag in blk.lower()
            for err_tag in (
                "không truy cập được",
                "không đọc được nội dung",
                "định dạng tệp",
                "trang trống hoặc chặn đọc tự động",
                "403",
                "404",
            )
        )
    ]
    return ["[Nội dung đọc được từ liên kết đính kèm]:\n" + "\n\n".join(blocks)] if blocks else []


async def _append_memory_record(ctx: dict[str, Any]) -> None:
    env = ctx["env"]
    ingame_name, roles_str = ctx["ingame_name"], ctx["roles_str"]
    memory_record = f"{ctx['display_msg']}{ctx['reply_ctx']}"
    if ctx["media_ctx"]:
        memory_record += f" | {ctx['media_ctx'][:350]}"
    mem_label_parts = [p for p in (f"Ingame: {ingame_name}" if ingame_name else "", roles_str) if p]
    mem_sender_label = f"{ctx['sender']} ({' | '.join(mem_label_parts)})"
    async with env['state_lock']:
        await env['asyncio'].to_thread(env['append_memory'], mem_sender_label, memory_record, "MEMBER")


def _learn_source_text(ctx: dict[str, Any]) -> str:
    return "\n".join(p for p in (ctx["content"], ctx["image_summary"], ctx["links_ctx"]) if p)


async def _record_main_chat_activity(ctx: dict[str, Any], learn_source_text: str) -> None:
    """Hóng chuyện + học có chọn lọc ở Chat chung (không trả lời chen vào kênh này)."""
    env = ctx["env"]
    display_msg = ctx["display_msg"]
    if display_msg and len(display_msg.strip()) >= 3 and not display_msg.strip().startswith(("/", "!", ".")):
        await env['asyncio'].to_thread(
            env['record_gossip_message'],
            ctx["sender"],
            ctx["roles_str"],
            display_msg,
            ctx["ingame_name"],
            "Chat chung",
            ctx["sect_name"],
        )
    if env['should_attempt_learning'](learn_source_text):
        env['_spawn_bot_task'](env['learn_from_message_bg'](ctx["sender"], learn_source_text, ctx["roles_str"]))


async def _collect_knowledge_context(ctx: dict[str, Any], q_lookup: str, stopwords: Any) -> tuple[str, str, bool, bool]:
    """Tra lịch sử + Kỳ Ngộ/Nhân Gian + tri thức FTS + web nếu cần."""
    env = ctx["env"]
    content = ctx["content"]
    need_history = await env['asyncio'].to_thread(env['_is_history_lookup_needed'], content)
    archive_ctx = await env['asyncio'].to_thread(env['search_historical_context'], content, stopwords) if need_history else ""
    if env['WATCH_CHANNEL_ID'] and any(k in content.lower() for k in ("chat chung", "kênh chung", "trà quán", "luận đạo", "bên kia", "hóng", "bàn gì", "nói gì")):
        gossip_now = await env['asyncio'].to_thread(env['get_recent_gossip_context'], 6)
        if gossip_now:
            archive_ctx = f"{archive_ctx}\n[TIN MỚI HÓNG TỪ CHAT CHUNG ({env['WATCH_CHANNEL_ID']})]:\n{gossip_now}".strip()

    ky_ngo_ctx, ky_ngo_is_list = await env['asyncio'].to_thread(env['search_ky_ngo_context'], content)
    ng_ctx, ng_is_list = await env['asyncio'].to_thread(env['search_nhan_gian_context'], content)
    is_full_list_req = ky_ngo_is_list or ng_is_list or any(
        k in content.lower()
        for k in ("băng quỳnh", "tọa độ", "toạ độ", "danh sách", "toàn bộ", "tất cả", "tổng hợp")
    )
    k_limit = 12 if is_full_list_req else 6
    knowledge_ctx = await env['asyncio'].to_thread(env['format_relevant_knowledge'], q_lookup, stopwords, k_limit)
    local_map_ctx = "\n\n".join(c for c in (ky_ngo_ctx, ng_ctx) if c)
    if local_map_ctx:
        knowledge_ctx = f"{local_map_ctx}\n\n{knowledge_ctx}".strip() if knowledge_ctx else local_map_ctx

    has_spec = bool(local_map_ctx) or await env['asyncio'].to_thread(env['has_specific_knowledge_match'], q_lookup, stopwords)
    need_web_lookup = (
        env['is_web_search_allowed'](content, has_media=bool(ctx["image_summary"] or ctx["links_ctx"]))
        and ((env['_is_deep_game_question'](content) or "?" in content) and not has_spec)
    )
    if need_web_lookup:
        discovered_ctx = await env['auto_discover_knowledge_if_missing'](
            q_lookup,
            context_text=archive_ctx,
            speaker=ctx["sender"],
            has_media=bool(ctx["image_summary"] or ctx["links_ctx"]),
        )
        if discovered_ctx:
            knowledge_ctx = f"{discovered_ctx}\n{knowledge_ctx}".strip() if knowledge_ctx and discovered_ctx not in knowledge_ctx else (knowledge_ctx or discovered_ctx)

    is_exact_quest = await env['asyncio'].to_thread(env['has_exact_quest_match'], content)
    ctx["need_history"] = need_history
    return archive_ctx, knowledge_ctx, is_full_list_req, is_exact_quest


def _prompt_prefixes(ctx: dict[str, Any], is_full_list_req: bool, is_exact_quest: bool) -> str:
    """Ghép các tiền tố chỉ dẫn: tôn kính + hướng dẫn + lịch sử."""
    env = ctx["env"]
    is_guide = ctx["is_guide"]
    ground_rule = (
        " [QUY TẮC SỰ THẬT: Chỉ nêu tọa độ (x, y), tên NPC, vật phẩm, kỹ năng và các bước thực hiện CÓ THẬT trong phần Tri thức ở trên; "
        "TUYỆT ĐỐI KHÔNG tự bịa thêm chiêu thức, tin đồn hay bước làm ngoài dữ liệu đã cung cấp; "
        "nếu chưa có tọa độ số thì phải nói thẳng là hiện chưa tra được tọa độ số chính xác] "
    )
    guide_prefix = (
        "[CHẾ ĐỘ LIỆT KÊ ĐẦY ĐỦ DỮ LIỆU - XUẤT TOÀN BỘ TỪNG KHU VỰC, TỪNG TỌA ĐỘ VÀ CHI TIẾT CÓ TRONG PHẦN TRI THỨC Ở TRÊN THÀNH CÁC GẠCH ĐẦU DÒNG RÕ RÀNG]: "
        if (is_guide and is_full_list_req)
        else (
            "[CHẾ ĐỘ TRA CỨU NHIỆM VỤ CHI TIẾT - BẮT BUỘC TRÌNH BÀY ĐẦY ĐỦ TỪ DỮ LIỆU KHO MAP: Tên & Loại/Phẩm cấp, Khu vực & Tọa độ, Điều kiện kích hoạt/Tiền đề (nếu có), và Cách thực hiện/Kết cục thành các gạch đầu dòng rõ ràng; KHÔNG được chỉ trả lời 1 câu nói đùa, KHÔNG được tự bịa thêm bước làm/kỹ năng ngoài dữ liệu kho map, vẫn giữ đúng giọng điệu nhân vật]: "
            if is_exact_quest
            else (
                "[CHẾ ĐỘ HƯỚNG DẪN CHI TIẾT - TRẢ LỜI ĐẦY ĐỦ CÁC MỤC LIÊN QUAN THÀNH GẠCH ĐẦU DÒNG RÕ RÀNG, VẪN GIỮ ĐÚNG GIỌNG ĐIỆU NHÂN VẬT]: "
                if is_guide
                else ""
            )
        )
    )
    history_prefix = (
        "[CHẾ ĐỘ TRA CỨU LỊCH SỬ - Dựa vào dữ liệu nhật ký lịch sử và tri thức đã lưu ở trên để trả lời chính xác ai đã nói gì/vào lúc nào]: "
        if ctx["archive_ctx"]
        else ""
    )
    is_respected = getattr(ctx["message"].author, "id", None) in env['get_characters_config']().get("RESPECTED_USER_IDS", set())
    respect_prefix = (
        f"[NGOẠI LỆ TÔN KÍNH BẮT BUỘC: '{ctx['sender']}' là nhân vật đặc biệt được tôn kính — TUYỆT ĐỐI KHÔNG được vô lễ, đanh đá, hăm dọa kiếm/roi hay trêu chọc quá trớn; hãy trả lời thật lễ phép, dịu dàng, tôn trọng và ân cần]: "
        if is_respected
        else ""
    )
    ctx["ground_rule"] = ground_rule
    return f"{respect_prefix}{guide_prefix}{history_prefix}"


async def _build_prompt_context(ctx: dict[str, Any]) -> None:
    """Chặng 5: dựng toàn bộ ngữ cảnh trả lời; có thể đặt ctx['stop'] cho Chat chung."""
    env = ctx["env"]
    _build_role_context(ctx)
    await _build_media_context(ctx)
    await _append_memory_record(ctx)

    learn_source_text = _learn_source_text(ctx)
    is_main_chat = ctx["flags"]["is_main_chat"]
    if is_main_chat:
        # Học có chọn lọc TRƯỚC khi dừng pipeline (Chat chung không trả lời).
        await _record_main_chat_activity(ctx, learn_source_text)
        ctx["stop"] = True
        return

    if ctx["media_ctx"] or env['should_attempt_learning'](learn_source_text):
        env['_spawn_bot_task'](env['learn_from_message_bg'](ctx["sender"], learn_source_text, ctx["roles_str"]))

    stopwords = env['get_characters_config']()["VN_STOPWORDS"]
    q_lookup = learn_source_text or ctx["content"]
    archive_ctx, knowledge_ctx, is_full_list_req, is_exact_quest = await _collect_knowledge_context(ctx, q_lookup, stopwords)
    ctx["archive_ctx"] = archive_ctx
    ctx["knowledge_ctx"] = knowledge_ctx
    ctx["is_full_list_req"] = is_full_list_req
    ctx["is_exact_quest"] = is_exact_quest
    ctx["is_guide"] = ctx["flags"]["is_library_channel"] or env['_is_deep_game_question'](ctx["content"]) or is_exact_quest
    ctx["stopwords"] = stopwords


async def _respond(ctx: dict[str, Any]) -> None:
    """Chặng 6: trả lời theo thứ tự ưu tiên (gọi tên → Băng Quỳnh → bắt nhịp)."""
    env = ctx["env"]
    message = ctx["message"]
    content = ctx["content"]
    ch_id = message.channel.id
    called_keys = ctx["called_keys"]
    is_guide = ctx["is_guide"]

    if called_keys:
        prefix = _prompt_prefixes(ctx, ctx["is_full_list_req"], ctx["is_exact_quest"])
        for ck in called_keys:
            inst = (
                f"{prefix}Thành viên '{ctx['sender']}'{ctx['role_ctx']} đang gọi bạn và nhắn: \"{ctx['display_msg']}\". "
                "Hãy phản hồi trực tiếp, đúng trọng tâm và nhắc tên/chức vụ tự nhiên nếu phù hợp."
            )
            env['_spawn_bot_task'](
                env['speak_as'](
                    ck,
                    inst,
                    mention_user_ids=[message.author.id],
                    is_guide=is_guide,
                    log_tag="AI_CALLED",
                    archive_context=ctx["archive_ctx"],
                    knowledge_context=ctx["knowledge_ctx"],
                    media_context=ctx["media_ctx"],
                    image_attachments=ctx["image_attachments"],
                    target_channel_id=ch_id,
                )
            )
        return

    if any(k in content.lower() for k in ("băng quỳnh", "toạ độ băng quỳnh", "tọa độ băng quỳnh")):
        await _send_bang_quynh_list(ctx)
        return

    need_history = ctx.get("need_history", False)
    beyond = ctx["is_guide"] or need_history or ctx["vis_cues"]["has_visual"] or env['_should_catch_random_chat'](
        content, has_media=bool(ctx["media_ctx"] or ctx["vis_cues"]["has_visual"])
    )
    if not beyond:
        return
    if is_guide:
        now_mono = env['time'].monotonic()
        cooldowns = env['_GUIDE_AUTHOR_COOLDOWN']
        if len(cooldowns) > 200:
            cooldowns.clear()
        last_g = cooldowns.get(message.author.id, 0.0)
        if (now_mono - last_g) < 6.0:
            return
        cooldowns[message.author.id] = now_mono
    prefix = _prompt_prefixes(ctx, ctx["is_full_list_req"], ctx["is_exact_quest"])
    inst = (
        f"{prefix}{ctx['ground_rule']} Thành viên '{ctx['sender']}'{ctx['role_ctx']} vừa gửi trên kênh: \"{ctx['display_msg']}\". "
        f"Hãy chủ động bắt nhịp trò chuyện tự nhiên với '{ctx['sender']}'."
    )
    env['_spawn_bot_task'](
        env['speak_as'](
            env['random'].choice(["char_1", "char_2"]),
            inst,
            mention_user_ids=[message.author.id],
            is_guide=is_guide,
            log_tag="AI_RANDOM",
            archive_context=ctx["archive_ctx"],
            knowledge_context=ctx["knowledge_ctx"],
            media_context=ctx["media_ctx"],
            image_attachments=ctx["image_attachments"],
            target_channel_id=ch_id,
        )
    )


async def _send_bang_quynh_list(ctx: dict[str, Any]) -> None:
    """Gửi danh sách Côn Lôn Băng Quỳnh theo từng chunk <= 1880 ký tự."""
    env = ctx["env"]
    message = ctx["message"]
    all_k = await env['asyncio'].to_thread(env['list_knowledge'], env['MAX_KNOWLEDGE_ITEMS'])
    bq_facts = []
    seen_b = set()
    for x in all_k:
        subj = str(x.get("subject", "")).strip()
        fact = str(x.get("fact", "")).strip()
        if "băng quỳnh" in f"{subj} {fact}".lower():
            line = f"• **{subj}**: {fact}" if subj else f"• {fact}"
            if line not in seen_b:
                seen_b.add(line)
                bq_facts.append(line)
    if not bq_facts:
        return
    chars = env['get_characters_config']()["characters"]
    spk_key = env['random'].choice(["char_1", "char_2"])
    header = f"<@{message.author.id}> **Côn Lôn Băng Quỳnh (7 khu vực — 60/60 điểm):**\n"
    chunks, cur = [], header
    for line in bq_facts:
        candidate = f"{cur}\n{line}".strip() if cur != header else f"{header}{line}"
        if len(candidate) <= 1880:
            cur = candidate
        else:
            chunks.append(cur)
            cur = f"**{chars[spk_key]['name']} (tiếp):**\n{line}"
    if cur.strip():
        chunks.append(cur)

    sent_any = False
    for idx, ch_txt in enumerate(chunks):
        if await env['send_webhook'](spk_key, ch_txt, mention_user_ids=[message.author.id] if idx == 0 else None, target_channel_id=message.channel.id):
            sent_any = True
    if sent_any:
        async with env['state_lock']:
            await env['asyncio'].to_thread(env['append_memory'], chars[spk_key]["name"], f"[Gửi danh sách Côn Lôn Băng Quỳnh cho {ctx['sender']}]", "AI_LIST")


async def process_bot_message(
    bot_mod: Any,
    bot: Any,
    message: Any,
    *,
    char_key: str,
    is_primary: bool,
    handle_commands: bool,
) -> None:
    env = _load_env(bot_mod)
    env["_bot"] = bot
    if _should_ignore(env, bot, message, is_primary):
        return
    if await _route_by_channel(env, message, handle_commands):
        return

    flags = _channel_flags(env, message)
    allowed_chat, content = await _enter_special_channels(env, message, flags, handle_commands)
    if not allowed_chat:
        return
    ctx: dict[str, Any] = {
        "env": env,
        "bot": bot,
        "message": message,
        "char_key": char_key,
        "handle_commands": handle_commands,
        "flags": flags,
        "content": content,
    }
    if not await _gather_media(ctx):
        return
    if await _handle_commands_stage(ctx):
        return
    await _build_prompt_context(ctx)
    if ctx.get("stop"):
        return
    await _respond(ctx)
