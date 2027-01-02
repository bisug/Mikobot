"""Small helpers for Telegram message operations."""

from __future__ import annotations

import asyncio


async def _delete_after(message, delay: float) -> None:
    try:
        await asyncio.sleep(delay)
        await message.delete()
    except Exception:
        return


def delete_later(message, delay: float = 5.0) -> None:
    asyncio.create_task(_delete_after(message, delay))
