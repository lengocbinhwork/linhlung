"""Callback registry ở tầng đáy shared/ để gỡ phụ thuộc vòng giữa services, community, economy và core.

Các module tầng trên (core.memory_engine, core.ai_engine, community.game_panels) tự đăng ký
khi được nạp (hoặc qua composition root core.bot). Không có import ngược từ shared/ lên tầng trên.
"""
from __future__ import annotations

from typing import Any, Callable

_MEMORY_HOOKS: dict[str, Callable[..., Any]] = {}
_AI_HOOKS: dict[str, Callable[..., Any]] = {}
_PANEL_COMMAND_HANDLER: Callable[..., Any] | None = None


def register_memory_hooks(**hooks: Callable[..., Any]) -> None:
    _MEMORY_HOOKS.update(hooks)


def register_ai_hooks(**hooks: Callable[..., Any]) -> None:
    _AI_HOOKS.update(hooks)


def register_panel_command_handler(handler: Callable[..., Any]) -> None:
    global _PANEL_COMMAND_HANDLER
    _PANEL_COMMAND_HANDLER = handler


def _get_memory_hook(name: str) -> Callable[..., Any]:
    fn = _MEMORY_HOOKS.get(name)
    if fn is None:
        raise RuntimeError(f"Memory hook '{name}' chưa được đăng ký (cần nạp core.memory_engine).")
    return fn


def _get_ai_hook(name: str) -> Callable[..., Any]:
    fn = _AI_HOOKS.get(name)
    if fn is None:
        raise RuntimeError(f"AI hook '{name}' chưa được đăng ký (cần nạp core.ai_engine).")
    return fn


# --- Memory wrappers ---
def upsert_knowledge_item(*args: Any, **kwargs: Any) -> Any:
    return _get_memory_hook("upsert_knowledge_item")(*args, **kwargs)


def format_relevant_knowledge(*args: Any, **kwargs: Any) -> Any:
    return _get_memory_hook("format_relevant_knowledge")(*args, **kwargs)


def export_knowledge_snapshot(*args: Any, **kwargs: Any) -> Any:
    return _get_memory_hook("export_knowledge_snapshot")(*args, **kwargs)


def upsert_member_profile(*args: Any, **kwargs: Any) -> Any:
    return _get_memory_hook("upsert_member_profile")(*args, **kwargs)


def upsert_member_ingame(*args: Any, **kwargs: Any) -> Any:
    return _get_memory_hook("upsert_member_ingame")(*args, **kwargs)


def append_memory(*args: Any, **kwargs: Any) -> Any:
    return _get_memory_hook("append_memory")(*args, **kwargs)


def pick_topic(*args: Any, **kwargs: Any) -> Any:
    return _get_memory_hook("pick_topic")(*args, **kwargs)


def search_historical_context(*args: Any, **kwargs: Any) -> Any:
    return _get_memory_hook("search_historical_context")(*args, **kwargs)


def pop_unshared_gossip(*args: Any, **kwargs: Any) -> Any:
    return _get_memory_hook("pop_unshared_gossip")(*args, **kwargs)


def cleanup_stale_unpinned_knowledge(*args: Any, **kwargs: Any) -> Any:
    return _get_memory_hook("cleanup_stale_unpinned_knowledge")(*args, **kwargs)


# --- AI wrappers ---
def generate_reply_sync(*args: Any, **kwargs: Any) -> Any:
    return _get_ai_hook("generate_reply_sync")(*args, **kwargs)


def get_last_spoken_char_key(*args: Any, **kwargs: Any) -> Any:
    return _get_ai_hook("get_last_spoken_char_key")(*args, **kwargs)


async def send_webhook(*args: Any, **kwargs: Any) -> Any:
    return await _get_ai_hook("send_webhook")(*args, **kwargs)


async def speak_as(*args: Any, **kwargs: Any) -> Any:
    return await _get_ai_hook("speak_as")(*args, **kwargs)


# --- Panel command wrapper ---
async def call_panel_command(*args: Any, **kwargs: Any) -> Any:
    if _PANEL_COMMAND_HANDLER is None:
        return False
    return await _PANEL_COMMAND_HANDLER(*args, **kwargs)
