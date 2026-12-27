import asyncio
import atexit

from core.bot import create_bot, create_command_bot
from shared import bot_lock
from shared.errors import DISCORD_ERRORS
from core.config import AYIN_BOT_TOKEN, DISCORD_BOT_TOKEN, JESSICA_BOT_TOKEN, LINHLUNG_BOT_TOKEN
from core.memory_engine import init_db


def _is_valid_token(tok: str) -> bool:
    return bool(tok and not tok.startswith("YOUR_"))


async def _run_bot_with_backoff(label: str, bot_factory, token: str, max_backoff: int = 60):
    import logging
    _log = logging.getLogger("linhlung.main")
    delay = 5
    while True:
        bot = None
        try:
            bot = bot_factory()
            await bot.start(token)
            return
        except asyncio.CancelledError:
            if bot is not None:
                try:
                    await bot.close()
                except DISCORD_ERRORS as close_exc:
                    _log.debug("[MULTI-BOT] Lỗi đóng bot %s khi hủy tác vụ: %s", label, close_exc)
            raise
        except Exception as exc:
            _log.error("[MULTI-BOT] %s lỗi: %s — thử lại sau %ss", label, exc, delay)
            if bot is not None:
                try:
                    await bot.close()
                except DISCORD_ERRORS as close_exc:
                    _log.debug("[MULTI-BOT] Lỗi đóng bot %s trước khi thử lại: %s", label, close_exc)
            await asyncio.sleep(delay)
            delay = min(max_backoff, delay * 2)


async def _run_multi_bots(jessica_token: str, mi_ty_token: str, linhlung_token: str):
    tasks = []
    has_j = _is_valid_token(jessica_token)
    has_a = _is_valid_token(mi_ty_token)
    has_l = _is_valid_token(linhlung_token)

    if has_j:
        tasks.append(_run_bot_with_backoff("char_1", lambda: create_bot(char_key="char_1", is_primary=True, handle_commands=not has_l), jessica_token))
    if has_a:
        tasks.append(_run_bot_with_backoff("char_2", lambda: create_bot(char_key="char_2", is_primary=not has_j, handle_commands=not has_l and not has_j), mi_ty_token))
    if has_l:
        tasks.append(_run_bot_with_backoff("cmd_bot", lambda: create_command_bot(char_key="cmd_bot"), linhlung_token))

    await asyncio.gather(*tasks, return_exceptions=True)


def _run_bots() -> None:
    has_j = _is_valid_token(JESSICA_BOT_TOKEN)
    has_a = _is_valid_token(AYIN_BOT_TOKEN)
    has_l = _is_valid_token(LINHLUNG_BOT_TOKEN)

    active_tokens = []
    if has_j:
        active_tokens.append(JESSICA_BOT_TOKEN)
    if has_a:
        active_tokens.append(AYIN_BOT_TOKEN)
    if has_l:
        active_tokens.append(LINHLUNG_BOT_TOKEN)

    # Chế độ 2 hoặc 3 bot song song (ví dụ: Jessica + Mị Tỷ + Linh Lung)
    if len(active_tokens) >= 2 and len(set(active_tokens)) == len(active_tokens):
        init_db()
        asyncio.run(
            _run_multi_bots(
                JESSICA_BOT_TOKEN if has_j else "",
                AYIN_BOT_TOKEN if has_a else "",
                LINHLUNG_BOT_TOKEN if has_l else "",
            )
        )
        return

    # Chế độ chỉ chạy bot lệnh Linh Lung
    if has_l and not has_j and not has_a:
        init_db()
        create_command_bot(char_key="cmd_bot").run(LINHLUNG_BOT_TOKEN)
        return

    if not DISCORD_BOT_TOKEN or DISCORD_BOT_TOKEN.startswith("YOUR_"):
        raise RuntimeError(
            "Vui lòng thiết lập biến môi trường JESSICA_BOT_TOKEN / AYIN_BOT_TOKEN / LINHLUNG_BOT_TOKEN (hoặc DISCORD_BOT_TOKEN) trong .env trước khi chạy."
        )
    init_db()
    char_key = "char_2" if (has_a and DISCORD_BOT_TOKEN == AYIN_BOT_TOKEN) else "char_1"
    create_bot(char_key=char_key, is_primary=True, handle_commands=True).run(DISCORD_BOT_TOKEN)


def main() -> None:
    """Khởi chạy bot kèm tệp cờ ``bot_running.lock`` cho Dashboard biết bot đang chạy."""
    flag = bot_lock.acquire()
    atexit.register(bot_lock.release, flag)
    try:
        _run_bots()
    finally:
        bot_lock.release(flag)


if __name__ == "__main__":
    main()
