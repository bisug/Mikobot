"""Small shared HTTP helpers for plugin fetches."""

from __future__ import annotations

from typing import Any

from Mikobot.state import state


async def fetch_json(
    url: str,
    params: dict | None = None,
    *,
    timeout: int = 10,
) -> Any:
    response = await state.get(url, params=params, timeout=timeout)
    response.raise_for_status()
    return response.json()
