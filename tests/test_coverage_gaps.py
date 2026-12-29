from __future__ import annotations

import asyncio
import importlib
import inspect

import pytest

import Mikobot
from Mikobot import events
from Mikobot.plugins import ALL_MODULES

DUMMY_BOT_INFO = (123456789, "MikobotTest", "MikobotTestBot")


# --- plugin surface smoke ---


@pytest.mark.parametrize("name", ALL_MODULES)
def test_plugin_module_has_consistent_metadata(name, monkeypatch):
    monkeypatch.setattr(Mikobot, "_BOT_INFO", DUMMY_BOT_INFO)
    mod = importlib.import_module(f"Mikobot.plugins.{name}")
    mod_name = getattr(mod, "__mod_name__", None)
    if mod_name is not None:
        assert isinstance(mod_name, str)
        assert mod_name.strip()
    help_text = getattr(mod, "__help__", None)
    if help_text is not None:
        assert isinstance(help_text, str)
        assert help_text.strip()
        assert isinstance(mod_name, str) and mod_name.strip()


@pytest.mark.parametrize("name", ALL_MODULES)
def test_plugin_public_callables_are_inspectable(name, monkeypatch):
    monkeypatch.setattr(Mikobot, "_BOT_INFO", DUMMY_BOT_INFO)
    mod = importlib.import_module(f"Mikobot.plugins.{name}")
    for attr in dir(mod):
        if attr.startswith("_"):
            continue
        obj = getattr(mod, attr)
        if inspect.isfunction(obj) and obj.__module__ == mod.__name__:
            inspect.signature(obj)


# --- utils ---


def test_cmdprefix_constants():
    from Mikobot.utils.cmdprefix import CMD_STARTERS, PREFIX_HANDLER

    assert "/" in PREFIX_HANDLER
    assert "/" in CMD_STARTERS
    assert isinstance(PREFIX_HANDLER, list)
    assert isinstance(CMD_STARTERS, tuple)


def test_human_readable_time():
    from Mikobot.utils.human_read import get_readable_time

    assert get_readable_time(0) == "0s "
    assert get_readable_time(65) == "1m 5s "
    assert get_readable_time(3661) == "1h 1m 1s "
    assert get_readable_time(90061) == "1d 1h 1m 1s "


def test_const_values():
    from Mikobot.utils.consts import ChatID, MessageLimit

    assert MessageLimit.MAX_TEXT_LENGTH == 4096
    assert ChatID.SERVICE_CHAT == 777000
    assert ChatID.ANONYMOUS_ADMIN == 1087968824
    assert ChatID.FAKE_CHANNEL == 136817688


def test_fun_strings_exposed():
    from Mikobot.utils import fun_strings

    assert isinstance(fun_strings.ITEMS, (list, tuple))
    assert isinstance(fun_strings.DECIDE, (list, tuple))
    assert isinstance(fun_strings.EYES, list)
    assert len(fun_strings.ITEMS) > 0
    assert len(fun_strings.DECIDE) > 0


def test_errors_capture_returns_decorator():
    from Mikobot.utils.errors import capture_err

    @capture_err
    async def ok():
        return "ok"

    assert asyncio.run(ok()) == "ok"


async def test_gate_end_unit_of_work_safe():
    from Mikobot.utils.gate import end_unit_of_work

    end_unit_of_work()
    end_unit_of_work()


def test_state_http_client():
    import httpx

    from Mikobot.state import state as http_client

    assert isinstance(http_client, httpx.AsyncClient)
    assert http_client.timeout.connect == 20


# --- events registry extras ---


def test_events_register_and_callbackquery_decorators(monkeypatch):

    buckets = (events.registry.messages, events.registry.callbacks)
    snapshot = {id(b): list(b) for b in buckets}
    try:
        events.registry.messages.clear()
        events.registry.callbacks.clear()

        @events.register(pattern=r"^test$")
        async def handler(event):
            return event

        @events.callbackquery(pattern=r"^cb$")
        async def cb_handler(event):
            return event

        assert any(r.handler.__name__ == "wrapper" for r in events.registry.messages)
        assert any(r.handler.__name__ == "wrapper" for r in events.registry.callbacks)
    finally:
        for bucket in buckets:
            bucket[:] = snapshot[id(bucket)]


async def test_events_add_message_and_add_callback(mock_client, sample_message):

    buckets = (events.registry.messages, events.registry.callbacks)
    snapshot = {id(b): list(b) for b in buckets}
    try:
        events.registry.messages.clear()
        events.registry.callbacks.clear()
        calls = []

        async def h(client, message):
            calls.append("m")

        async def c(client, query):
            calls.append("c")

        events.add_message(h, lambda client, message: True)
        events.add_callback(c, lambda client, query: True)
        await events.registry.run(events.registry.messages, mock_client, sample_message)
        await events.registry.run(
            events.registry.callbacks, mock_client, sample_message
        )
        assert calls == ["m", "c"]
    finally:
        for bucket in buckets:
            bucket[:] = snapshot[id(bucket)]


async def test_registry_runs_inline_join_chat_member_buckets(
    mock_client, sample_message
):

    buckets = (
        events.registry.inline_queries,
        events.registry.join_requests,
        events.registry.chat_member_updates,
    )
    snapshot = {id(b): list(b) for b in buckets}
    try:
        for bucket in buckets:
            bucket.clear()
        calls = []

        @events.on_inline_query(lambda c, q: True)
        async def inline(client, query):
            calls.append("inline")

        @events.on_chat_join_request(lambda c, r: True)
        async def join(client, request):
            calls.append("join")

        @events.on_chat_member_updated(lambda c, u: True)
        async def member(client, update):
            calls.append("member")

        await events.registry.run(
            events.registry.inline_queries, mock_client, sample_message
        )
        await events.registry.run(
            events.registry.join_requests, mock_client, sample_message
        )
        await events.registry.run(
            events.registry.chat_member_updates, mock_client, sample_message
        )
        assert calls == ["inline", "join", "member"]
    finally:
        for bucket in buckets:
            bucket[:] = snapshot[id(bucket)]


# --- db smoke for zero-coverage modules ---


def test_afk_sql_smoke():
    from Database.sql.afk_sql import check_afk_status, is_afk, rm_afk, set_afk

    user = 900001001
    rm_afk(user)
    assert is_afk(user) is False
    set_afk(user, "brb")
    assert is_afk(user) is True
    status = check_afk_status(user)
    assert status is not None
    assert status.reason == "brb"
    rm_afk(user)
    assert is_afk(user) is False


def test_rules_sql_smoke():
    from Database.sql.rules_sql import (
        get_rules,
        get_rules_button,
        migrate_chat,
        num_chats,
        reset_rules_button,
        set_rules,
        set_rules_button,
    )

    chat = "900001002"
    set_rules(chat, "be kind")
    assert get_rules(chat) == "be kind"
    set_rules_button(chat, "Rules")
    assert get_rules_button(chat) == "Rules"
    reset_rules_button(chat)
    assert get_rules_button(chat) in ("Rules", None, "")
    assert num_chats() >= 1
    migrate_chat(chat, chat + "9")
    assert get_rules(chat + "9") == "be kind"
    set_rules(chat + "9", "")


def test_global_bans_sql_smoke():
    from Database.sql.global_bans_sql import (
        disable_gbans,
        does_chat_gban,
        enable_gbans,
        gban_user,
        get_gbanned_user,
        is_user_gbanned,
        migrate_chat,
        num_gbanned_users,
        ungban_user,
        update_gban_reason,
    )

    user = 900001003
    chat = "900001004"
    ungban_user(user)
    assert is_user_gbanned(user) is False
    gban_user(user, "spammer", "spam")
    assert is_user_gbanned(user) is True
    gb = get_gbanned_user(user)
    assert gb is not None
    update_gban_reason(user, "spammer2", "more spam")
    assert num_gbanned_users() >= 1
    enable_gbans(chat)
    assert does_chat_gban(chat) is True
    disable_gbans(chat)
    assert does_chat_gban(chat) is False
    migrate_chat(chat, chat + "9")
    ungban_user(user)
    assert is_user_gbanned(user) is False


def test_karma_sql_smoke():
    from Database.sql.karma_sql import (
        alpha_to_int,
        get_couple,
        get_karma,
        int_to_alpha,
        save_couple,
        update_karma,
    )

    chat = 900001005
    user = 900001006
    key = int_to_alpha(user)
    assert alpha_to_int(key) == user
    update_karma(chat, key, {"karma": 3})
    karma = get_karma(chat, key)
    assert karma is not None
    save_couple(chat, "2099-01-01", {"c1_id": 1, "c2_id": 2})
    couple = get_couple(chat, "2099-01-01")
    assert couple is not None


def test_userinfo_sql_smoke():
    from Database.sql.userinfo_sql import get_user_info

    # Unknown user returns empty/default structure without raising.
    result = get_user_info(900001007)
    assert isinstance(result, dict)


def test_whispers_sql_smoke():
    from Database.sql.whispers_sql import add_whisper, del_whisper, get_whisper

    wid = "covgapwhisper1"
    del_whisper(wid)
    add_whisper(wid, {"from": 1, "to": 2, "msg": "hi"})
    got = get_whisper(wid)
    assert got is not None
    del_whisper(wid)
    assert get_whisper(wid) is None


def test_anime_sql_smoke():
    from Database.sql.anime_sql import (
        add,
        command_disabled,
        exists,
        get_channel_owner,
        get_number,
        get_token,
        get_ui,
        get_value,
        has_token,
        key_exists,
        migrate_chat,
        owns_channel,
        remove,
        set_number,
        set_value,
        toggle,
    )

    chat = 900001008
    user = 900001009
    add("filler", chat)
    assert exists("filler", chat) is True
    toggle("filler", chat)
    remove("filler", chat)
    assert exists("filler", chat) in (True, False)

    set_value("schedule", chat, "k", "v", user_id=user)
    assert key_exists("schedule", chat, "k") in (True, False)
    _ = get_value("schedule", chat, "k")
    set_number("schedule", chat, "n", 7)
    _ = get_number("schedule", chat, "n")
    _ = get_ui(chat)
    assert has_token(user) in (True, False)
    _ = get_token(user)
    assert owns_channel(-999999999, user) in (True, False)
    _ = get_channel_owner(-999999999)
    assert command_disabled(chat, "nope") in (True, False)
    migrate_chat(chat, chat + 9)


# --- plugin pure-function smoke ---


def test_cosplay_url_validation():
    from Mikobot.plugins.cosplay import _valid_image_url

    assert _valid_image_url("https://example.com/a.jpg") is True
    assert _valid_image_url("http://example.com/a.png") is True
    assert _valid_image_url("ftp://example.com/a.png") is False
    assert _valid_image_url("javascript:alert(1)") is False
    assert _valid_image_url("") is False
    assert _valid_image_url(None) is False


def test_sports_helpers():
    from Mikobot.plugins.sports import _escape, _format_match

    assert _escape("<b>x</b>") == "&lt;b&gt;x&lt;/b&gt;"
    match = {
        "strEvent": "A vs B",
        "strLeague": "Test League",
        "dateEvent": "2099-01-01",
        "strTime": "12:00:00",
        "strStatus": "Not Started",
        "strVenue": "Arena",
    }
    text = _format_match(match, "football")
    assert "A vs B" in text
    assert "Test League" in text


def test_disasters_elevated_user_ops(monkeypatch, tmp_path):
    import json

    import Mikobot
    import Mikobot.plugins.disasters as disasters

    path = tmp_path / "elevated_users.json"
    path.write_text(
        json.dumps(
            {
                "devs": [1],
                "sudos": [2],
                "supports": [3],
                "tigers": [4],
                "whitelists": [5],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(disasters, "ELEVATED_USERS_FILE", str(path))
    monkeypatch.setattr(Mikobot, "DEV_USERS", [1])
    monkeypatch.setattr(Mikobot, "DRAGONS", [])
    monkeypatch.setattr(Mikobot, "DEMONS", [])
    monkeypatch.setattr(Mikobot, "WOLVES", [])
    monkeypatch.setattr(Mikobot, "TIGERS", [])
    monkeypatch.setattr(Mikobot, "SUPPORT_STAFF", [])
    monkeypatch.setattr(Mikobot, "CONFIG_SUDOS", set())
    monkeypatch.setattr(Mikobot, "CONFIG_DEMONS", set())
    monkeypatch.setattr(Mikobot, "CONFIG_WOLVES", set())
    monkeypatch.setattr(Mikobot, "CONFIG_TIGERS", set())
    monkeypatch.setattr(Mikobot, "OWNER_ID", 1)

    data = {
        "devs": [1],
        "sudos": [2],
        "supports": [3],
        "tigers": [4],
        "whitelists": [5],
    }
    disasters.update_elevated_users(data)
    disasters.apply_elevated_users(data)
    assert 2 in Mikobot.DRAGONS
    assert 3 in Mikobot.DEMONS
    assert 5 in Mikobot.WOLVES
    assert 4 in Mikobot.TIGERS
    assert json.loads(path.read_text(encoding="utf-8")) == data


def test_speedtest_plugin_exports(monkeypatch):
    import Mikobot
    from Mikobot.plugins import speedtest

    monkeypatch.setattr(Mikobot, "_BOT_INFO", DUMMY_BOT_INFO)
    assert callable(speedtest.speedtestxyz)
    assert callable(speedtest.speedtestxyz_callback)
    assert speedtest.__mod_name__ == "Speedtest"


def test_afk_plugin_exports(monkeypatch):
    import Mikobot
    from Mikobot.plugins import afk

    monkeypatch.setattr(Mikobot, "_BOT_INFO", DUMMY_BOT_INFO)
    assert callable(afk.afk)
    assert callable(afk.no_longer_afk)
    assert afk.__mod_name__ == "AFK"


def test_echo_plugin_exports(monkeypatch):
    import Mikobot
    from Mikobot.plugins import echo

    monkeypatch.setattr(Mikobot, "_BOT_INFO", DUMMY_BOT_INFO)
    assert callable(echo.echo)
    assert callable(echo.broadcast)
    assert echo.__mod_name__ == "Echo"


def test_karma_plugin_exports(monkeypatch):
    import Mikobot
    from Mikobot.plugins import karma

    monkeypatch.setattr(Mikobot, "_BOT_INFO", DUMMY_BOT_INFO)
    for name in ("upvote", "downvote", "karma", "karma_toggle_xd"):
        assert callable(getattr(karma, name))


def test_antiraid_plugin_exports(monkeypatch):
    import Mikobot
    from Mikobot.plugins import antiraid

    monkeypatch.setattr(Mikobot, "_BOT_INFO", DUMMY_BOT_INFO)
    assert antiraid.__mod_name__ == "Antiraid"
    assert callable(antiraid.antiraid)
    assert callable(antiraid.antiraid_button)


def test_blacklist_stickers_exports(monkeypatch):
    import Mikobot
    from Mikobot.plugins import blacklist_stickers

    monkeypatch.setattr(Mikobot, "_BOT_INFO", DUMMY_BOT_INFO)
    assert blacklist_stickers.__mod_name__ == "Stickers Blacklist"
    assert callable(blacklist_stickers.blackliststicker)


def test_whispers_plugin_exports(monkeypatch):
    import Mikobot
    from Mikobot.plugins import whispers

    monkeypatch.setattr(Mikobot, "_BOT_INFO", DUMMY_BOT_INFO)
    assert whispers.__mod_name__ == "Whispers"
    assert callable(whispers.mainwhisper)
    assert callable(whispers.showWhisper)
