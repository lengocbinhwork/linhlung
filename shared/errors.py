"""Nhóm exception cụ thể dùng thay cho ``except Exception`` (Giai đoạn 2).

Mục tiêu: thu hẹp phạm vi bắt lỗi ở các ranh giới I/O, DB, Discord và JSON để lỗi
lập trình thật (TypeError, AttributeError, logic sai) không bị nuốt im lặng.
Các nhóm ở đây chỉ gồm exception đã biết và luôn an toàn khi thư viện tùy chọn
(aiohttp/discord) không được cài đặt.
"""
from __future__ import annotations

import asyncio
import sqlite3

try:
    import aiohttp
except ImportError:  # pragma: no cover - môi trường tối giản
    aiohttp = None  # type: ignore[assignment]

try:
    import discord
except ImportError:  # pragma: no cover - môi trường tối giản
    discord = None  # type: ignore[assignment]

try:
    from google.genai import errors as _genai_errors
except ImportError:  # pragma: no cover - môi trường tối giản
    _genai_errors = None  # type: ignore[assignment]

#: Lỗi mạng/HTTP khi tải tài nguyên bên ngoài (ảnh, GIF, sticker, trang web...).
NET_ERRORS: tuple[type[BaseException], ...] = (asyncio.TimeoutError, OSError, ValueError)

#: Lỗi đọc/ghi tệp JSON cấu hình (JSONDecodeError là con của ValueError).
JSON_ERRORS: tuple[type[BaseException], ...] = (OSError, ValueError, TypeError)

#: Lỗi SQLite.
DB_ERRORS: tuple[type[BaseException], ...] = (sqlite3.Error,)

#: Lỗi DB + I/O tệp đi kèm.
DB_IO_ERRORS: tuple[type[BaseException], ...] = DB_ERRORS + (OSError,)

#: Lỗi khi gọi SDK AI (Gemini): timeout/mạng + lỗi API có cấu trúc của google-genai.
AI_ERRORS: tuple[type[BaseException], ...] = NET_ERRORS + (RuntimeError, TypeError, AttributeError)
if _genai_errors is not None and hasattr(_genai_errors, "APIError"):
    AI_ERRORS = AI_ERRORS + (_genai_errors.APIError,)

if aiohttp is not None:
    NET_ERRORS += (aiohttp.ClientError,)

#: Lỗi có thể gặp ở luồng UI/panel (Discord + DB + mạng + dữ liệu JSON + kiểu).
#: Dùng thay cho ``except Exception`` để không nuốt lỗi lập trình thật.
UI_ERRORS: tuple[type[BaseException], ...] = (
    NET_ERRORS + JSON_ERRORS + DB_ERRORS + (AttributeError, KeyError, IndexError, RuntimeError)
)

if discord is not None:
    DISCORD_ERRORS: tuple[type[BaseException], ...] = (discord.HTTPException, OSError, ValueError)
    #: Lỗi khi đăng ký/điều khiển View, nút bấm (Discord UI).
    DISCORD_VIEW_ERRORS: tuple[type[BaseException], ...] = (ValueError, TypeError) + DISCORD_ERRORS
else:  # pragma: no cover
    DISCORD_ERRORS = (OSError, ValueError)
    DISCORD_VIEW_ERRORS = (ValueError, TypeError) + DISCORD_ERRORS

UI_ERRORS = UI_ERRORS + DISCORD_ERRORS + DISCORD_VIEW_ERRORS
