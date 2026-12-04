"""Regressions for the per-message hot paths: caching and bounded work."""

from __future__ import annotations

import asyncio
import threading
from collections import namedtuple
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from pyrogram import filters
from pyrogram.enums import ChatMemberStatus, ChatType

from Database.sql import locks_sql
from Mikobot import events
from Mikobot.plugins import antinsfw, cust_filters, fsub, users

Prediction = namedtuple("Prediction", ["sfw", "nsfw"])
NSFW_PREDICTION = Prediction(sfw=0.1, nsfw=0.9)


# --- fsub: channel membership must be remembered between messages ----------------


async def test_participant_check_caches_a_positive_result():
    fsub.PARTICIPANT_CACHE.clear()
    with patch(
        "Mikobot.plugins.fsub.app.get_chat_member", new_callable=AsyncMock
    ) as mocked:
        assert await fsub.participant_check("cachedchannel", 424242) is True
        assert await fsub.participant_check("cachedchannel", 424242) is True

    assert mocked.await_count == 1


# --- antinsfw: downloads must be bounded, classification off the shared pool -----


async def test_scan_media_bounds_concurrent_downloads(monkeypatch):
    monkeypatch.setattr(antinsfw, "DOWNLOAD_SLOTS", asyncio.Semaphore(1))
    inflight = 0
    peak = 0

    async def fake_prepare(*_args, **_kwargs):
        nonlocal inflight, peak
        inflight += 1
        peak = max(peak, inflight)
        await asyncio.sleep(0.01)
        inflight -= 1
        return None

    monkeypatch.setattr(antinsfw, "prepare_scan_file", fake_prepare)

    def message(unique_id):
        msg = MagicMock()
        msg.photo = MagicMock(file_unique_id=unique_id)
        msg.document = msg.sticker = msg.animation = None
        msg.video = msg.video_note = None
        return msg

    msgs = [message("first"), message("second")]
    client = AsyncMock()

    await asyncio.gather(
        *(antinsfw.scan_media(client, msg, media=("file", "image")) for msg in msgs)
    )

    assert peak == 1


async def test_scan_uses_a_dedicated_executor(monkeypatch):
    seen = {}

    def fake_classify(_targets):
        seen["thread"] = threading.current_thread().name
        return NSFW_PREDICTION

    monkeypatch.setattr(antinsfw, "_classify_sync", fake_classify)

    await antinsfw._scan([b"frame"])

    assert seen["thread"].startswith("nsfw")


# --- locks: cache reads must not query, and the match is computed once -----------


class _NoLocks:
    def __getattr__(self, _name):
        return False


async def test_del_lockables_uses_the_loaded_cache_and_deletes(monkeypatch):
    from Mikobot.plugins import locks as locks_plugin

    loaded = _NoLocks()
    loaded.url = True

    member = SimpleNamespace(status=ChatMemberStatus.OWNER, privileges=None)

    monkeypatch.setattr(locks_plugin.sql, "cached_locks", MagicMock(return_value=loaded))
    monkeypatch.setattr(
        locks_plugin.sql,
        "get_locks",
        MagicMock(side_effect=AssertionError("cache hit must not query")),
    )
    monkeypatch.setattr(locks_plugin.sql, "get_lock_action", MagicMock(return_value=None))
    monkeypatch.setattr(
        locks_plugin, "is_user_admin", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(locks_plugin, "is_approved", MagicMock(return_value=False))
    monkeypatch.setattr(
        locks_plugin,
        "get_chat_administrators",
        AsyncMock(return_value={123456789: member}),
    )
    monkeypatch.setattr(locks_plugin, "_is_allowlisted", MagicMock(return_value=False))
    monkeypatch.setattr(
        locks_plugin.toggle_sql, "is_toggle_on", MagicMock(return_value=False)
    )

    client = AsyncMock()
    client.me.id = 123456789

    message = MagicMock()
    message.chat.id = -1001234567890
    message.from_user = SimpleNamespace(id=7, first_name="user")
    message.entities = [SimpleNamespace(type="url")]
    message.caption_entities = None
    message.reply_to_message = None
    message.sender_chat = None
    message.delete = AsyncMock()
    message.message_thread_id = None

    await locks_plugin.del_lockables(client, message)

    message.delete.assert_awaited_once()
    client.get_chat_member.assert_not_called()


def test_cached_locks_reads_memory_without_a_session():
    locks_sql.PERM_CACHE[str(-100999)] = "cached"
    try:
        assert locks_sql.cached_locks(-100999) == "cached"
        assert locks_sql.cached_locks(-100000) is None
    finally:
        locks_sql.PERM_CACHE.pop(str(-100999), None)


# --- registry: command handlers are not evaluated for non-command updates --------


async def _fake_client():
    client = AsyncMock()
    client.me.id = 123456789
    client.me.username = "MikobotTestBot"
    return client


def _plain_message(text):
    return SimpleNamespace(
        chat=SimpleNamespace(id=-1001, type=ChatType.SUPERGROUP),
        from_user=SimpleNamespace(id=7, is_bot=False),
        text=text,
        caption=None,
        id=1,
    )


async def test_plain_text_never_calls_a_command_filter(monkeypatch):
    calls = 0
    command_filter = filters.command("ping")
    original = type(command_filter).__call__

    async def spy(self, client, update):
        nonlocal calls
        calls += 1
        return await original(self, client, update)

    monkeypatch.setattr(type(command_filter), "__call__", spy)

    registry = events.Registry()

    @events.on_message(command_filter)
    async def handler(_client, _message):
        raise AssertionError("handler must not run")

    registry.add(registry.messages, (command_filter,), handler, False)
    await registry.run(registry.messages, await _fake_client(), _plain_message("hello"))

    assert calls == 0


async def test_a_real_command_still_runs_its_handler():
    registry = events.Registry()
    ran = []

    @events.on_message(filters.command("ping"))
    async def handler(_client, _message):
        ran.append(True)

    registry.add(registry.messages, (filters.command("ping"),), handler, False)
    await registry.run(registry.messages, await _fake_client(), _plain_message("/ping"))

    assert ran == [True]


# --- custom filters: the trigger regex is compiled once --------------------------


def test_trigger_pattern_is_compiled_once():
    first = cust_filters._trigger_pattern("Hello")
    second = cust_filters._trigger_pattern("Hello")

    assert first is second
    assert first.search("say hello world")


# --- broadcast: ids are read, not every user row ---------------------------------


async def test_broadcast_reads_ids_instead_of_full_rows():
    client = AsyncMock()
    message = MagicMock()
    message.from_user.id = 123456789
    message.text = "/gcast -user hi"
    message.reply_to_message = None
    status = MagicMock(edit_text=AsyncMock())
    message.reply_text = AsyncMock(return_value=status)

    with patch.object(users.sql, "get_all_user_ids", return_value=[111]):
        await users.broadcast_cmd(client, message)

    client.send_message.assert_awaited_once_with(111, "hi")
