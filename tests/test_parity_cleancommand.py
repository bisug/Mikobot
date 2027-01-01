from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from Mikobot.plugins import parity_misc


@pytest.fixture(autouse=True)
def _known_commands(monkeypatch):
    monkeypatch.setattr(
        parity_misc,
        "_KNOWN_COMMANDS",
        frozenset({"ban", "mute", "warn", "start"}),
    )


def _message(text="/ban", user_id=42, is_bot=False):
    command = text.split()[0].lstrip("/!.$*+-")
    if "@" in command:
        command = command.split("@", 1)[0]
    args = text.split()[1:]
    return SimpleNamespace(
        text=text,
        caption=None,
        command=[command, *args],
        from_user=SimpleNamespace(id=user_id, is_bot=is_bot),
        chat=SimpleNamespace(id=-1001),
    )


@pytest.mark.asyncio
async def test_command_kind_admin_for_recognized_admin_command(monkeypatch):
    monkeypatch.setattr(parity_misc, "is_user_admin", AsyncMock(return_value=True))
    client = SimpleNamespace(me=SimpleNamespace(username="MikoBot"))

    kind = await parity_misc._command_kind(_message("/ban 123"), client)

    assert kind == "admin"


@pytest.mark.asyncio
async def test_command_kind_user_for_recognized_user_command(monkeypatch):
    monkeypatch.setattr(parity_misc, "is_user_admin", AsyncMock(return_value=False))
    client = SimpleNamespace(me=SimpleNamespace(username="MikoBot"))

    kind = await parity_misc._command_kind(_message("/start"), client)

    assert kind == "user"


@pytest.mark.asyncio
async def test_command_kind_other_for_unrecognized_command(monkeypatch):
    monkeypatch.setattr(parity_misc, "is_user_admin", AsyncMock(return_value=False))
    client = SimpleNamespace(me=SimpleNamespace(username="MikoBot"))

    kind = await parity_misc._command_kind(_message("/weather"), client)

    assert kind == "other"


@pytest.mark.asyncio
async def test_command_kind_other_for_command_addressed_to_other_bot(monkeypatch):
    monkeypatch.setattr(parity_misc, "is_user_admin", AsyncMock(return_value=True))
    client = SimpleNamespace(me=SimpleNamespace(username="MikoBot"))

    kind = await parity_misc._command_kind(_message("/ban@OtherBot 123"), client)

    assert kind == "other"


@pytest.mark.asyncio
async def test_command_kind_keeps_command_addressed_to_this_bot(monkeypatch):
    monkeypatch.setattr(parity_misc, "is_user_admin", AsyncMock(return_value=True))
    client = SimpleNamespace(me=SimpleNamespace(username="MikoBot"))

    kind = await parity_misc._command_kind(_message("/ban@MikoBot 123"), client)

    assert kind == "admin"


@pytest.mark.asyncio
async def test_command_kind_other_for_bot_sender(monkeypatch):
    monkeypatch.setattr(parity_misc, "is_user_admin", AsyncMock(return_value=False))
    client = SimpleNamespace(me=SimpleNamespace(username="MikoBot"))

    kind = await parity_misc._command_kind(_message("/start", is_bot=True), client)

    assert kind == "other"


@pytest.mark.asyncio
async def test_command_kind_admin_for_anonymous_admin_sender(monkeypatch):
    monkeypatch.setattr(parity_misc, "is_user_admin", AsyncMock(return_value=False))
    client = SimpleNamespace(me=SimpleNamespace(username="MikoBot"))
    message = SimpleNamespace(
        text="/ban 123",
        caption=None,
        command=["ban", "123"],
        from_user=None,
        sender_chat=SimpleNamespace(id=-1001),
        chat=SimpleNamespace(id=-1001),
    )

    kind = await parity_misc._command_kind(message, client)

    assert kind == "admin"


@pytest.mark.asyncio
async def test_clean_command_types_shows_available_types(monkeypatch):
    monkeypatch.setattr(
        parity_misc, "_selection", AsyncMock(return_value=frozenset({"admin"}))
    )
    message = SimpleNamespace(
        chat=SimpleNamespace(id=-1001),
        reply_text=AsyncMock(),
    )

    await parity_misc.clean_command_types(None, message)

    text = message.reply_text.await_args.args[0]
    assert "Available command types:" in text
    assert "admin: admin commands" in text
    assert "Currently cleaning: admin." in text
