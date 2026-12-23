"""Xử lý luồng sự kiện on_message tách từ core/bot.py (giữ create_bot & on_message gọn <100 dòng)."""
from __future__ import annotations

from typing import Any


async def process_bot_message(
    bot_mod: Any,
    bot: Any,
    message: Any,
    *,
    char_key: str,
    is_primary: bool,
    handle_commands: bool,
) -> None:
    ADMIN_CMD_CHANNEL_ID = getattr(bot_mod, 'ADMIN_CMD_CHANNEL_ID')
    AI_TEAM_CHANNEL_ID = getattr(bot_mod, 'AI_TEAM_CHANNEL_ID')
    ANNOUNCEMENT_CHANNEL_ID = getattr(bot_mod, 'ANNOUNCEMENT_CHANNEL_ID')
    BOT_LOG_CHANNEL_ID = getattr(bot_mod, 'BOT_LOG_CHANNEL_ID')
    GOSSIP_CHANNEL_ID = getattr(bot_mod, 'GOSSIP_CHANNEL_ID')
    HALL_OF_FAME_CHANNEL_ID = getattr(bot_mod, 'HALL_OF_FAME_CHANNEL_ID')
    LIBRARY_CHANNEL_ID = getattr(bot_mod, 'LIBRARY_CHANNEL_ID')
    MAX_KNOWLEDGE_ITEMS = getattr(bot_mod, 'MAX_KNOWLEDGE_ITEMS')
    MEDIA_CONTRIB_CHANNEL_ID = getattr(bot_mod, 'MEDIA_CONTRIB_CHANNEL_ID')
    REGISTER_CHANNEL_ID = getattr(bot_mod, 'REGISTER_CHANNEL_ID')
    RULES_CHANNEL_ID = getattr(bot_mod, 'RULES_CHANNEL_ID')
    SECT_CHANNEL_ID = getattr(bot_mod, 'SECT_CHANNEL_ID')
    WATCH_CHANNEL_ID = getattr(bot_mod, 'WATCH_CHANNEL_ID')
    _GUIDE_AUTHOR_COOLDOWN = getattr(bot_mod, '_GUIDE_AUTHOR_COOLDOWN')
    _MANAGED_BOT_IDS = getattr(bot_mod, '_MANAGED_BOT_IDS')
    _extract_reply_context = getattr(bot_mod, '_extract_reply_context')
    _handle_media_contribution = getattr(bot_mod, '_handle_media_contribution')
    _handle_register_message = getattr(bot_mod, '_handle_register_message')
    _handle_rules_or_announcement = getattr(bot_mod, '_handle_rules_or_announcement')
    _handle_sect_message = getattr(bot_mod, '_handle_sect_message')
    _is_admin_or_lookup_cmd_text = getattr(bot_mod, '_is_admin_or_lookup_cmd_text')
    _is_deep_game_question = getattr(bot_mod, '_is_deep_game_question')
    _is_history_lookup_needed = getattr(bot_mod, '_is_history_lookup_needed')
    _is_register_channel = getattr(bot_mod, '_is_register_channel')
    _maybe_react_to_message = getattr(bot_mod, '_maybe_react_to_message')
    _resolve_mentioned_characters = getattr(bot_mod, '_resolve_mentioned_characters')
    _run_sync_baodanh = getattr(bot_mod, '_run_sync_baodanh')
    _should_catch_random_chat = getattr(bot_mod, '_should_catch_random_chat')
    _spawn_bot_task = getattr(bot_mod, '_spawn_bot_task')
    analyze_visual_cues = getattr(bot_mod, 'analyze_visual_cues')
    append_memory = getattr(bot_mod, 'append_memory')
    asyncio = getattr(bot_mod, 'asyncio')
    auto_discover_knowledge_if_missing = getattr(bot_mod, 'auto_discover_knowledge_if_missing')
    collect_image_attachments = getattr(bot_mod, 'collect_image_attachments')
    describe_images_with_gemini_sync = getattr(bot_mod, 'describe_images_with_gemini_sync')
    extract_gif_urls_from_message = getattr(bot_mod, 'extract_gif_urls_from_message')
    extract_links_context = getattr(bot_mod, 'extract_links_context')
    fetch_sticker_and_gif_bytes = getattr(bot_mod, 'fetch_sticker_and_gif_bytes')
    format_member_roles_str = getattr(bot_mod, 'format_member_roles_str')
    format_relevant_knowledge = getattr(bot_mod, 'format_relevant_knowledge')
    get_characters_config = getattr(bot_mod, 'get_characters_config')
    get_member_profile_by_id = getattr(bot_mod, 'get_member_profile_by_id')
    get_member_roles = getattr(bot_mod, 'get_member_roles')
    get_recent_gossip_context = getattr(bot_mod, 'get_recent_gossip_context')
    handle_admin_commands = getattr(bot_mod, 'handle_admin_commands')
    handle_economy_command = getattr(bot_mod, 'handle_economy_command')
    handle_lookup_commands = getattr(bot_mod, 'handle_lookup_commands')
    has_admin_sync_permission = getattr(bot_mod, 'has_admin_sync_permission')
    has_exact_quest_match = getattr(bot_mod, 'has_exact_quest_match')
    has_specific_knowledge_match = getattr(bot_mod, 'has_specific_knowledge_match')
    is_web_search_allowed = getattr(bot_mod, 'is_web_search_allowed')
    learn_from_message_bg = getattr(bot_mod, 'learn_from_message_bg')
    list_knowledge = getattr(bot_mod, 'list_knowledge')
    process_hall_of_fame_activity = getattr(bot_mod, 'process_hall_of_fame_activity')
    random = getattr(bot_mod, 'random')
    record_gossip_message = getattr(bot_mod, 'record_gossip_message')
    resolve_called_characters = getattr(bot_mod, 'resolve_called_characters')
    search_historical_context = getattr(bot_mod, 'search_historical_context')
    search_ky_ngo_context = getattr(bot_mod, 'search_ky_ngo_context')
    search_nhan_gian_context = getattr(bot_mod, 'search_nhan_gian_context')
    send_webhook = getattr(bot_mod, 'send_webhook')
    should_attempt_learning = getattr(bot_mod, 'should_attempt_learning')
    speak_as = getattr(bot_mod, 'speak_as')
    state_lock = getattr(bot_mod, 'state_lock')
    time = getattr(bot_mod, 'time')
    upsert_member_profile = getattr(bot_mod, 'upsert_member_profile')
    if not is_primary or getattr(message.author, "bot", False) or message.author.id == bot.user.id or message.author.id in _MANAGED_BOT_IDS or message.webhook_id is not None:
        return
    ch_id = message.channel.id
    if BOT_LOG_CHANNEL_ID and ch_id == BOT_LOG_CHANNEL_ID:
        return
    if MEDIA_CONTRIB_CHANNEL_ID and ch_id == MEDIA_CONTRIB_CHANNEL_ID:
        await _handle_media_contribution(message)
        return
    if RULES_CHANNEL_ID and ch_id == RULES_CHANNEL_ID:
        await _handle_rules_or_announcement(message, channel_kind="rules")
        return
    if ANNOUNCEMENT_CHANNEL_ID and ch_id == ANNOUNCEMENT_CHANNEL_ID:
        await _handle_rules_or_announcement(message, channel_kind="announcement")
        return
    if _is_register_channel(message.channel):
        low_reg = (message.content or "").strip().lower()
        if low_reg == "ssyncbaodanh":
            if handle_commands and has_admin_sync_permission(message.author):
                await _run_sync_baodanh(message)
            return
        await _handle_register_message(message, is_edit=False)
        return

    parent_id = getattr(message.channel, "parent_id", 0) or 0
    if HALL_OF_FAME_CHANNEL_ID and ch_id == HALL_OF_FAME_CHANNEL_ID:
        return
    is_admin_cmd_channel = bool(ADMIN_CMD_CHANNEL_ID and ch_id == ADMIN_CMD_CHANNEL_ID)
    is_library_channel = bool(LIBRARY_CHANNEL_ID and (ch_id == LIBRARY_CHANNEL_ID or parent_id == LIBRARY_CHANNEL_ID))
    is_sect_channel = bool(SECT_CHANNEL_ID and ch_id == SECT_CHANNEL_ID)
    is_gossip_channel = bool(GOSSIP_CHANNEL_ID and ch_id == GOSSIP_CHANNEL_ID)
    is_main_chat = bool(WATCH_CHANNEL_ID and ch_id == WATCH_CHANNEL_ID)
    is_ai_team_channel = bool(AI_TEAM_CHANNEL_ID and ch_id == AI_TEAM_CHANNEL_ID)

    if handle_commands and is_main_chat:
        _spawn_bot_task(process_hall_of_fame_activity(message, bot))
    if is_gossip_channel:
        raw_txt = (message.content or "").strip()
        if handle_commands:
            if await handle_economy_command(message, raw_txt, raw_txt.lower()):
                return
        return
    if is_sect_channel:
        await _handle_sect_message(message)

    # Jessica & AYin CHỈ trò chuyện tại Tổ đội AI (AI_TEAM_CHANNEL_ID) và hóng chuyện im lặng tại Chat chung (WATCH_CHANNEL_ID).
    allowed_chat = (is_main_chat or is_ai_team_channel)
    if not allowed_chat:
        return
    content = (message.content or "").strip()

    image_attachments = await collect_image_attachments(message)
    sticker_items = getattr(message, "stickers", None) or []
    sticker_names = [str(getattr(st, "name", "") or "").strip() for st in sticker_items if getattr(st, "name", "")]
    gif_urls = extract_gif_urls_from_message(message)
    all_visual_imgs = await fetch_sticker_and_gif_bytes(message, image_attachments, gif_urls)

    if not content and not all_visual_imgs and not sticker_names:
        return
    low_cmd = content.lower()
    if handle_commands:
        if await handle_admin_commands(message, content, low_cmd):
            return
    elif _is_admin_or_lookup_cmd_text(content):
        return

    reply_ctx, replied_char, ref_user = await _extract_reply_context(message)

    if handle_commands:
        if await handle_lookup_commands(message, content, low_cmd, bot, ref_user):
            return

    if is_admin_cmd_channel:
        return

    sender = getattr(message.author, "display_name", None) or message.author.name
    roles_str = format_member_roles_str(get_member_roles(message.author))
    await asyncio.to_thread(upsert_member_profile, sender, str(message.author.id), roles_str)
    prof = await asyncio.to_thread(get_member_profile_by_id, str(message.author.id))
    ingame_name = str((prof or {}).get("ingame_name") or "").strip()
    sect_name = str((prof or {}).get("sect") or "").strip()
    if ch_id in (AI_TEAM_CHANNEL_ID, MEDIA_CONTRIB_CHANNEL_ID, REGISTER_CHANNEL_ID):
        _spawn_bot_task(_maybe_react_to_message(message, content))

    ign_part = f" | Ingame đã khai báo: {ingame_name}" if ingame_name else ""
    sect_part = f" | Lưu phái: {sect_name}" if sect_name and sect_name.lower() not in roles_str.lower() else ""
    role_ctx = f" [Role Discord của '{sender}': {roles_str}{sect_part}{ign_part}]"
    mentioned_keys, _clean_mention_txt = _resolve_mentioned_characters(content, message)
    text_called_keys = resolve_called_characters(content)
    called_keys = list(dict.fromkeys(mentioned_keys + text_called_keys)) or ([replied_char] if replied_char else [])

    vis_cues = analyze_visual_cues(content, gif_urls=gif_urls, has_image_att=bool(image_attachments))
    links_ctx = await extract_links_context(content) if content else ""
    image_summary = (
        await asyncio.to_thread(describe_images_with_gemini_sync, all_visual_imgs, content)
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
        clean_link_blocks = [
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
        if clean_link_blocks:
            media_parts.append("[Nội dung đọc được từ liên kết đính kèm]:\n" + "\n\n".join(clean_link_blocks))
    media_ctx = "\n\n".join(media_parts)

    display_msg = _clean_mention_txt or content or (
        f"[Gửi sticker: {', '.join(sticker_names)}]"
        if sticker_names and not image_attachments
        else (
            f"[Gửi {len(image_attachments)} hình ảnh tài liệu]"
            + (f" + sticker: {', '.join(sticker_names)}" if sticker_names else "")
        )
    )
    memory_record = f"{display_msg}{reply_ctx}"
    if media_ctx:
        memory_record += f" | {media_ctx[:350]}"

    mem_label_parts = [p for p in (f"Ingame: {ingame_name}" if ingame_name else "", roles_str) if p]
    mem_sender_label = f"{sender} ({' | '.join(mem_label_parts)})"
    async with state_lock:
        await asyncio.to_thread(append_memory, mem_sender_label, memory_record, "MEMBER")

    learn_source_text = "\n".join(p for p in (content, image_summary, links_ctx) if p)
    if is_main_chat:
        if display_msg and len(display_msg.strip()) >= 3 and not display_msg.strip().startswith(("/", "!", ".")):
            await asyncio.to_thread(
                record_gossip_message,
                sender,
                roles_str,
                display_msg,
                ingame_name,
                "Chat chung",
                sect_name,
            )
        # Âm thầm học kiến thức CÓ CHỌN LỌC trên Chat chung (không kích hoạt bởi emoji/sticker đơn thuần).
        if should_attempt_learning(learn_source_text):
            _spawn_bot_task(learn_from_message_bg(sender, learn_source_text, roles_str))
        # Chỉ hóng chuyện & học có chọn lọc ở Chat chung (WATCH_CHANNEL_ID), KHÔNG gửi tin trả lời chen vào kênh này.
        return

    if media_ctx or should_attempt_learning(learn_source_text):
        _spawn_bot_task(learn_from_message_bg(sender, learn_source_text, roles_str))

    stopwords = get_characters_config()["VN_STOPWORDS"]
    need_history = await asyncio.to_thread(_is_history_lookup_needed, content)
    archive_ctx = await asyncio.to_thread(search_historical_context, content, stopwords) if need_history else ""
    if WATCH_CHANNEL_ID and any(k in content.lower() for k in ("chat chung", "kênh chung", "trà quán", "luận đạo", "bên kia", "hóng", "bàn gì", "nói gì")):
        gossip_now = await asyncio.to_thread(get_recent_gossip_context, 6)
        if gossip_now:
            archive_ctx = f"{archive_ctx}\n[TIN MỚI HÓNG TỪ CHAT CHUNG ({WATCH_CHANNEL_ID})]:\n{gossip_now}".strip()
    q_lookup = learn_source_text or content
    ky_ngo_ctx, ky_ngo_is_list = await asyncio.to_thread(search_ky_ngo_context, content)
    ng_ctx, ng_is_list = await asyncio.to_thread(search_nhan_gian_context, content)
    is_full_list_req = ky_ngo_is_list or ng_is_list or any(
        k in content.lower()
        for k in ("băng quỳnh", "tọa độ", "toạ độ", "danh sách", "toàn bộ", "tất cả", "tổng hợp")
    )
    k_limit = 12 if is_full_list_req else 6
    knowledge_ctx = await asyncio.to_thread(format_relevant_knowledge, q_lookup, stopwords, k_limit)
    local_map_ctx = "\n\n".join(c for c in (ky_ngo_ctx, ng_ctx) if c)
    if local_map_ctx:
        knowledge_ctx = f"{local_map_ctx}\n\n{knowledge_ctx}".strip() if knowledge_ctx else local_map_ctx

    has_spec = bool(local_map_ctx) or await asyncio.to_thread(has_specific_knowledge_match, q_lookup, stopwords)
    need_web_lookup = (
        is_web_search_allowed(content, has_media=bool(image_summary or links_ctx))
        and ((_is_deep_game_question(content) or "?" in content) and not has_spec)
    )
    if need_web_lookup:
        discovered_ctx = await auto_discover_knowledge_if_missing(
            q_lookup,
            context_text=archive_ctx,
            speaker=sender,
            has_media=bool(image_summary or links_ctx),
        )
        if discovered_ctx:
            if knowledge_ctx:
                if discovered_ctx not in knowledge_ctx:
                    knowledge_ctx = f"{discovered_ctx}\n{knowledge_ctx}".strip()
            else:
                knowledge_ctx = discovered_ctx

    is_exact_quest = await asyncio.to_thread(has_exact_quest_match, content)
    is_guide = is_library_channel or _is_deep_game_question(content) or is_exact_quest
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
        if archive_ctx
        else ""
    )
    is_respected = getattr(message.author, "id", None) in get_characters_config().get("RESPECTED_USER_IDS", set())
    respect_prefix = (
        f"[NGOẠI LỆ TÔN KÍNH BẮT BUỘC: '{sender}' là nhân vật đặc biệt được tôn kính — TUYỆT ĐỐI KHÔNG được vô lễ, đanh đá, hăm dọa kiếm/roi hay trêu chọc quá trớn; hãy trả lời thật lễ phép, dịu dàng, tôn trọng và ân cần]: "
        if is_respected
        else ""
    )

    if called_keys:
        for ck in called_keys:
            inst = (
                f"{respect_prefix}{guide_prefix}{history_prefix}Thành viên '{sender}'{role_ctx} đang gọi bạn và nhắn: \"{display_msg}\". "
                "Hãy phản hồi trực tiếp, đúng trọng tâm và nhắc tên/chức vụ tự nhiên nếu phù hợp."
            )
            _spawn_bot_task(
                speak_as(
                    ck,
                    inst,
                    mention_user_ids=[message.author.id],
                    is_guide=is_guide,
                    log_tag="AI_CALLED",
                    archive_context=archive_ctx,
                    knowledge_context=knowledge_ctx,
                    media_context=media_ctx,
                    image_attachments=image_attachments,
                    target_channel_id=ch_id,
                )
            )
        return

    if any(k in content.lower() for k in ("băng quỳnh", "toạ độ băng quỳnh", "tọa độ băng quỳnh")):
        all_k = await asyncio.to_thread(list_knowledge, MAX_KNOWLEDGE_ITEMS)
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
        if bq_facts:
            chars = get_characters_config()["characters"]
            spk_key = random.choice(["char_1", "char_2"])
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
                if await send_webhook(spk_key, ch_txt, mention_user_ids=[message.author.id] if idx == 0 else None, target_channel_id=ch_id):
                    sent_any = True
            if sent_any:
                async with state_lock:
                    await asyncio.to_thread(append_memory, chars[spk_key]["name"], f"[Gửi danh sách Côn Lôn Băng Quỳnh cho {sender}]", "AI_LIST")
            return

    if is_guide or need_history or vis_cues["has_visual"] or _should_catch_random_chat(content, has_media=bool(media_ctx or vis_cues["has_visual"])):
        if is_guide:
            now_mono = time.monotonic()
            if len(_GUIDE_AUTHOR_COOLDOWN) > 200:
                _GUIDE_AUTHOR_COOLDOWN.clear()
            last_g = _GUIDE_AUTHOR_COOLDOWN.get(message.author.id, 0.0)
            if (now_mono - last_g) < 6.0:
                return
            _GUIDE_AUTHOR_COOLDOWN[message.author.id] = now_mono
        inst = (
            f"{respect_prefix}{guide_prefix}{history_prefix}{ground_rule} Thành viên '{sender}'{role_ctx} vừa gửi trên kênh: \"{display_msg}\". "
            f"Hãy chủ động bắt nhịp trò chuyện tự nhiên với '{sender}'."
        )
        _spawn_bot_task(
            speak_as(
                random.choice(["char_1", "char_2"]),
                inst,
                mention_user_ids=[message.author.id],
                is_guide=is_guide,
                log_tag="AI_RANDOM",
                archive_context=archive_ctx,
                knowledge_context=knowledge_ctx,
                media_context=media_ctx,
                image_attachments=image_attachments,
                target_channel_id=ch_id,
            )
        )
