from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


@pytest.mark.asyncio
async def test_error_callback_sends_failure_report_to_event_logs(monkeypatch):
    import Mikobot.__main__ as main

    client = SimpleNamespace(send_message=AsyncMock(), send_document=AsyncMock())
    update = SimpleNamespace(
        from_user=SimpleNamespace(id=42, first_name="Alice"),
        chat=SimpleNamespace(id=-1001, title="Test Chat"),
    )
    handler = SimpleNamespace(callback=lambda: None)
    handler.callback.__module__ = "Mikobot.plugins.testmod"
    handler.callback.__qualname__ = "boom_handler"

    monkeypatch.setattr(main, "EVENT_LOGS", -100999)

    try:
        raise RuntimeError("boom")
    except RuntimeError as exc:
        await main.error_callback(client, exc, handler, update, [], [])

    client.send_message.assert_awaited_once()
    chat_id, text = client.send_message.await_args.args[:2]
    assert chat_id == -100999
    assert "Bot failure report" in text
    assert "Time affected:" in text
    assert "Location: Mikobot.plugins.testmod.boom_handler" in text
    assert "Affected: message user=42 chat=-1001" in text
    assert "RuntimeError: boom" in text
    assert "Traceback:" in text
    client.send_document.assert_not_awaited()


@pytest.mark.asyncio
async def test_error_callback_skips_when_no_event_logs(monkeypatch):
    import Mikobot.__main__ as main

    client = SimpleNamespace(send_message=AsyncMock(), send_document=AsyncMock())
    update = SimpleNamespace(from_user=None, chat=None)
    handler = SimpleNamespace(callback=lambda: None)
    monkeypatch.setattr(main, "EVENT_LOGS", None)

    try:
        raise RuntimeError("boom")
    except RuntimeError as exc:
        await main.error_callback(client, exc, handler, update, [], [])

    client.send_message.assert_not_awaited()
    client.send_document.assert_not_awaited()
