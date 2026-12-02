"""Focused regressions for blocklist, filter and lock parity additions."""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from pyrogram.enums import ChatType

from Database.sql import blacklist_sql, locks_sql


@pytest.fixture
def plugins():
    """Import plugins at test time, not collection time.

    The event registry is global and other tests clear it, so a module-level
    import here would leave later handler lookups with an empty registry.
    """
    from Mikobot.plugins import blacklist, captcha, cust_filters, locks

    return SimpleNamespace(
        blacklist=blacklist, captcha=captcha, cust_filters=cust_filters, locks=locks
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("spam", ("spam", "", "")),
        ("spam {ban}", ("spam", "ban", "")),
        ("spam {kick}", ("spam", "kick", "")),
        ("spam {mute}", ("spam", "mute", "")),
        ("spam {warn}", ("spam", "warn", "")),
        ("spam {tban 2w}", ("spam", "tban", "2w")),
        ("{tmute 1h}", ("", "tmute", "1h")),
        ("spam {sban}", ("spam", "sban", "")),
        ("spam {skick}", ("spam", "skick", "")),
        ("spam {smute}", ("spam", "smute", "")),
        ("spam {swarn}", ("spam", "swarn", "")),
        ("spam {unknown}", ("spam {unknown}", "", "")),
    ],
)
def test_parse_action_modifier(plugins, text, expected):
    assert plugins.blacklist.parse_action_modifier(text) == expected
    assert plugins.locks.parse_lock_action(text) == expected


def test_parse_trigger_list_keeps_quoted_phrases(plugins):
    items, reason = plugins.blacklist.parse_trigger_list(
        '(hi, hey, "hey there") spam {ban}'
    )
    assert items == ["hi", "hey", "hey there"]
    assert reason == "spam {ban}"


def test_parse_add_arguments_splits_items_and_modifier(plugins):
    parsed = plugins.blacklist.parse_add_arguments(
        '(hi, hey, "hey there") spam {tban 2w}'
    )
    assert parsed == (["hi", "hey", "hey there"], "spam", "tban", "2w")


def test_parse_add_arguments_keeps_single_trigger(plugins):
    assert plugins.blacklist.parse_add_arguments("hello world {mute}") == (
        ["hello world"],
        "",
        "mute",
        "",
    )
    assert plugins.blacklist.parse_add_arguments("hello world") == (
        ["hello world"],
        "",
        "",
        "",
    )


def test_new_settings_columns_exist(plugins):
    assert hasattr(blacklist_sql.BlacklistSettings, "default_reason")
    assert hasattr(blacklist_sql.BlackListFilters, "action")
    for name in (
        "cashtag",
        "checklist",
        "comment",
        "cjk",
        "cyrillic",
        "emojionly",
        "externalreply",
        "forwardstory",
        "guestbot",
        "zalgo",
        "botlink",
        "videonote",
        "stickerpremium",
        "stickeranimated",
    ):
        assert hasattr(locks_sql.Permissions, name)
        assert name in plugins.locks.LOCK_TYPES


def _message(text, command, chat_id=-100, user_id=7):
    message = MagicMock()
    message.chat.type = ChatType.GROUP
    message.chat.id = chat_id
    message.chat.title = "Test"
    message.from_user.id = user_id
    message.from_user.first_name = "Tester"
    message.text = text
    message.command = command
    message.message_thread_id = None
    message.delete = AsyncMock()
    message.reply_text = AsyncMock()
    return message


async def test_addblocklist_bulk_stores_each_item(plugins, monkeypatch):
    blacklist = plugins.blacklist
    sql = MagicMock()
    monkeypatch.setattr(blacklist, "sql", sql)
    monkeypatch.setattr(blacklist, "connected", AsyncMock(return_value=False))
    monkeypatch.setattr(blacklist, "send_message", AsyncMock())

    message = _message(
        '/addblocklist (hi, hey, "hey there") spam {ban}',
        ["addblocklist", "(hi,", "hey,", "hey there)", "spam", "{ban}"],
    )
    await blacklist.add_blacklist(MagicMock(), message)

    assert sql.add_to_blacklist.call_args_list == [
        call(-100, "hi", "spam", "ban", ""),
        call(-100, "hey", "spam", "ban", ""),
        call(-100, "hey there", "spam", "ban", ""),
    ]


async def test_rmblocklist_bulk_removes_each_item(plugins, monkeypatch):
    blacklist = plugins.blacklist
    sql = MagicMock()
    sql.rm_from_blacklist.return_value = True
    monkeypatch.setattr(blacklist, "sql", sql)
    monkeypatch.setattr(blacklist, "connected", AsyncMock(return_value=False))
    monkeypatch.setattr(blacklist, "send_message", AsyncMock())

    message = _message(
        '/rmblocklist (hi, "hey there")',
        ["rmblocklist", "(hi,", "hey there)"],
    )
    await blacklist.unblacklist(MagicMock(), message)

    assert sql.rm_from_blacklist.call_args_list == [
        call(-100, "hi"),
        call(-100, "hey there"),
    ]


async def test_rmblocklistall_clears_every_trigger(plugins, monkeypatch):
    blacklist = plugins.blacklist
    sql = MagicMock()
    sql.rm_all_blacklist.return_value = 4
    monkeypatch.setattr(blacklist, "sql", sql)
    monkeypatch.setattr(blacklist, "connected", AsyncMock(return_value=False))
    monkeypatch.setattr(blacklist, "send_message", AsyncMock())

    await blacklist.rm_blacklist_all(
        MagicMock(), _message("/rmblocklistall", ["rmblocklistall"])
    )
    sql.rm_all_blacklist.assert_called_once_with(-100)


async def test_setblocklistreason_stores_reason(plugins, monkeypatch):
    blacklist = plugins.blacklist
    sql = MagicMock()
    monkeypatch.setattr(blacklist, "sql", sql)
    monkeypatch.setattr(blacklist, "connected", AsyncMock(return_value=False))
    monkeypatch.setattr(blacklist, "send_message", AsyncMock())

    await blacklist.set_blocklist_reason(
        MagicMock(),
        _message("/setblocklistreason spam", ["setblocklistreason", "spam"]),
    )
    sql.set_default_reason.assert_called_once_with(-100, "spam")


async def test_stored_action_overrides_global_blacklist_mode(plugins, monkeypatch):
    blacklist = plugins.blacklist
    sql = MagicMock()
    sql.get_chat_blacklist.return_value = {"bad"}
    sql.get_blacklist_setting.return_value = (1, "0")
    sql.get_delete_message.return_value = False
    sql.get_trigger_action.return_value = ("stored reason", "ban", "")
    sql.get_default_reason.return_value = "default reason"
    sql.is_silent_type.return_value = False
    monkeypatch.setattr(blacklist, "sql", sql)
    monkeypatch.setattr(blacklist, "is_user_admin", AsyncMock(return_value=False))
    monkeypatch.setattr(blacklist, "is_approved", lambda *_args: False)
    monkeypatch.setattr(blacklist, "extract_text", AsyncMock(return_value="bad"))

    client = MagicMock()
    client.ban_chat_member = AsyncMock()
    client.send_message = AsyncMock()
    await blacklist.del_blacklist(client, _message("bad", ["bad"]))

    client.ban_chat_member.assert_awaited_once()
    assert "stored reason" in client.send_message.await_args.args[1]


def test_lock_predicates_detect_kurigram_fields(plugins):
    locks = plugins.locks
    message = MagicMock()
    message.text = "$USD hello"
    message.caption = None
    entity = MagicMock()
    entity.type = "cashtag"
    message.entities = [entity]
    assert locks.LOCK_TYPES["cashtag"](message)

    message.text = "\u0421\u043f\u0430\u0441\u0438\u0431\u043e"
    assert locks.LOCK_TYPES["cyrillic"](message)
    message.text = "\u4f60\u597d"
    assert locks.LOCK_TYPES["cjk"](message)
    message.text = "h\u0301a\u0301h\u0301"
    assert locks.LOCK_TYPES["zalgo"](message)
    message.text = "\U0001f600\U0001f680"
    assert locks.LOCK_TYPES["emojionly"](message)
    message.text = "see https://t.me/mybot?start=x"
    assert locks.LOCK_TYPES["botlink"](message)


async def test_locks_list_shows_every_locktype(plugins, monkeypatch):
    locks = plugins.locks
    sql = MagicMock()
    sql.get_locks.return_value = None
    monkeypatch.setattr(locks, "sql", sql)
    client = MagicMock()
    client.get_chat = AsyncMock(return_value=MagicMock(permissions=None))
    monkeypatch.setattr(locks, "client", client)

    text = await locks.build_locktype_list(-100)
    for name in (*locks.LOCK_TYPES, *locks.LOCK_CHAT_RESTRICTION):
        assert name in text


async def test_lockwarns_toggles_shared_toggle(plugins, monkeypatch):
    locks = plugins.locks
    monkeypatch.setattr(locks, "connected", AsyncMock(return_value=False))
    monkeypatch.setattr(locks.toggle_sql, "is_toggle_on", MagicMock(return_value=False))
    set_toggle = MagicMock()
    monkeypatch.setattr(locks.toggle_sql, "set_toggle", set_toggle)

    await locks.lockwarns(MagicMock(), _message("/lockwarns on", ["lockwarns", "on"]))
    set_toggle.assert_called_once_with(-100, locks.LOCK_WARNS, True)


async def test_lock_with_reason_stores_action_per_type(plugins, monkeypatch):
    locks = plugins.locks
    sql = MagicMock()
    monkeypatch.setattr(locks, "sql", sql)
    monkeypatch.setattr(locks, "connected", AsyncMock(return_value=False))
    monkeypatch.setattr(locks, "send_message", AsyncMock())

    message = _message(
        "/lock url button ### spam {ban}",
        ["lock", "url", "button", "###", "spam", "{ban}"],
    )
    await locks.lock_with_reason(MagicMock(), message)

    assert sql.update_lock.call_args_list == [
        call(-100, "url", locked=True),
        call(-100, "button", locked=True),
    ]
    assert sql.set_lock_action.call_args_list == [
        call(-100, "url", "spam {ban}"),
        call(-100, "button", "spam {ban}"),
    ]


def test_command_aliases_registered(plugins):
    def has_alias(handler, alias):
        return alias in inspect.getsource(handler)

    assert has_alias(plugins.cust_filters.rmall_filters, "stopall")
    assert has_alias(plugins.captcha.captcha_buttons, "setcaptchatext")
    assert has_alias(plugins.blacklist.add_blacklist, "addblocklist")
    assert has_alias(plugins.blacklist.unblacklist, "rmblocklist")


async def test_reply_filter_omits_empty_reply_markup(plugins, monkeypatch):
    from Mikobot.plugins.helper_funcs.msg_types import Types

    cf = plugins.cust_filters
    filt = SimpleNamespace(
        keyword="test1",
        reply_text="hi",
        file_type=Types.TEXT,
        file_id=None,
        reply=None,
        has_buttons=False,
    )
    sql = MagicMock()
    sql.get_chat_triggers.return_value = ["test1"]
    sql.get_filter.return_value = filt
    sql.get_buttons.return_value = []
    monkeypatch.setattr(cf, "sql", sql)
    monkeypatch.setattr(cf, "extract_text", AsyncMock(return_value="test1"))
    monkeypatch.setattr(cf.MessageHandlerChecker, "check_user", lambda _uid: False)

    message = MagicMock()
    message.chat = SimpleNamespace(
        id=-1001, type=ChatType.SUPERGROUP, title="Grp", is_forum=False
    )
    message.from_user = SimpleNamespace(
        id=42, first_name="Alice", last_name=None, username="alice"
    )
    message.reply_text = AsyncMock()

    await cf.reply_filter(MagicMock(), message)

    message.reply_text.assert_awaited_once()
    assert message.reply_text.await_args.kwargs["reply_markup"] is None


def test_build_keyboard_parser_uses_live_bot_username(monkeypatch):
    from Mikobot.plugins.helper_funcs.misc import build_keyboard_parser

    monkeypatch.setattr("Mikobot._BOT_INFO", (1, "Mikobot", "LiveBot"))
    btn = SimpleNamespace(name="Rules", url="{rules}", same_line=False)

    rows = build_keyboard_parser(-100123, [btn])

    assert rows[0][0].url == "http://t.me/LiveBot?start=-100123"


def test_button_markdown_parser_styles_and_non_bmp_entities():
    from pyrogram.enums import ButtonStyle, MessageEntityType
    from pyrogram.parser.utils import add_surrogates
    from pyrogram.types import Message, MessageEntity

    from Mikobot.plugins.helper_funcs.misc import build_keyboard, revert_buttons
    from Mikobot.plugins.helper_funcs.string_handling import (
        button_markdown_parser,
        calc_utf16_offset,
        entities_map,
    )

    body = (
        "𝐓𝐄𝐀𝐌 Welcome!\n"
        "[📖 CLICK HERE TO SEE RULES](buttonurl://http://t.me/MissRose_bot?start=rules_-1002429397912)\n"
        "[TEAM JJK](buttonurl#primary://http://t.me/TEAM_NETWORK_JJk)\n"
        "[ORDER](buttonurl#success://https://t.me/addlist/gT-JE1s9HZs5OTI1:same)\n"
        "[CRUNCHYROLL OFFICIAL](buttonurl#danger://https://t.me/TNJLINKPROVIDER_BOT?start=LTEwMDM2MTUzODYxMjI)"
    )
    full_text = f"/setwelcome {body}"
    urls = [
        "http://t.me/MissRose_bot?start=rules_-1002429397912",
        "http://t.me/TEAM_NETWORK_JJk",
        "https://t.me/addlist/gT-JE1s9HZs5OTI1",
        "https://t.me/TNJLINKPROVIDER_BOT?start=LTEwMDM2MTUzODYxMjI",
    ]
    sur = add_surrogates(full_text)
    entities = [
        MessageEntity(
            type=MessageEntityType.URL,
            offset=sur.index(u),
            length=len(u),
        )
        for u in urls
    ]
    msg = Message(id=1, text=full_text, entities=entities)

    text, buttons = button_markdown_parser(
        body,
        entities=entities_map(msg),
        offset=calc_utf16_offset(full_text, body),
    )

    assert text.strip() == "𝐓𝐄𝐀𝐌 Welcome!"
    assert buttons == [
        ("📖 CLICK HERE TO SEE RULES", urls[0], False, None),
        ("TEAM JJK", urls[1], False, "primary"),
        ("ORDER", urls[2], True, "success"),
        ("CRUNCHYROLL OFFICIAL", urls[3], False, "danger"),
    ]

    btn_objs = [
        SimpleNamespace(name=n, url=u, same_line=s, style=st) for n, u, s, st in buttons
    ]
    rows = build_keyboard(btn_objs)
    assert len(rows) == 3
    assert len(rows[1]) == 2
    assert rows[0][0].style == ButtonStyle.PRIMARY
    assert rows[1][0].style == ButtonStyle.PRIMARY
    assert rows[1][1].style == ButtonStyle.SUCCESS
    assert rows[2][0].style == ButtonStyle.DANGER
    assert "buttonurl#primary://" in revert_buttons(btn_objs)
    assert "buttonurl#success://" in revert_buttons(btn_objs)


def test_get_welcome_and_note_type_preserve_styled_buttons_and_replies():
    from pyrogram.enums import MessageEntityType
    from pyrogram.parser.utils import add_surrogates
    from pyrogram.types import Message, MessageEntity

    from Mikobot.plugins.helper_funcs.msg_types import (
        Types,
        get_note_type,
        get_welcome_type,
    )

    reply_text = (
        "𝐓𝐄𝐀𝐌 Rules\n"
        "[📖 CLICK HERE TO SEE RULES](buttonurl://http://t.me/MissRose_bot?start=rules_-1002429397912)\n"
        "[TEAM JJK](buttonurl#primary://http://t.me/TEAM_NETWORK_JJk)"
    )
    sur = add_surrogates(reply_text)
    url1 = "http://t.me/MissRose_bot?start=rules_-1002429397912"
    url2 = "http://t.me/TEAM_NETWORK_JJk"
    ents = [
        MessageEntity(type=MessageEntityType.URL, offset=sur.index(u), length=len(u))
        for u in (url1, url2)
    ]

    welc_msg = Message(
        id=2,
        text="/setwelcome",
        reply_to_message=Message(id=1, text=reply_text, entities=ents),
    )
    w_text, w_type, _, w_buttons = get_welcome_type(welc_msg)
    assert w_type == Types.BUTTON_TEXT
    assert w_text.strip() == "𝐓𝐄𝐀𝐌 Rules"
    assert w_buttons == [
        ("📖 CLICK HERE TO SEE RULES", url1, False, None),
        ("TEAM JJK", url2, False, "primary"),
    ]

    note_msg = Message(
        id=4,
        text="/save rules",
        reply_to_message=Message(
            id=3,
            caption=reply_text,
            caption_entities=ents,
            photo=SimpleNamespace(file_id="photo-1"),
        ),
    )
    note_name, n_text, n_type, n_content, n_buttons = get_note_type(note_msg)
    assert note_name == "rules"
    assert n_type == Types.PHOTO
    assert n_content == "photo-1"
    assert n_text.strip() == "𝐓𝐄𝐀𝐌 Rules"
    assert len(n_buttons) == 2


@pytest.mark.asyncio
async def test_filter_cmd_reply_with_styled_buttons(monkeypatch):
    from pyrogram.enums import ChatType, MessageEntityType
    from pyrogram.parser.utils import add_surrogates
    from pyrogram.types import MessageEntity

    import Mikobot.plugins.cust_filters as cf

    reply_body = (
        "𝐓𝐄𝐀𝐌 Welcome!\n"
        "[📖 RULES](buttonurl://http://t.me/MissRose_bot?start=rules_-1002429397912)\n"
        "[ORDER](buttonurl#success://https://t.me/addlist/gT-JE1s9HZs5OTI1:same)"
    )
    sur = add_surrogates(reply_body)
    url1 = "http://t.me/MissRose_bot?start=rules_-1002429397912"
    url2 = "https://t.me/addlist/gT-JE1s9HZs5OTI1"
    ents = [
        MessageEntity(type=MessageEntityType.URL, offset=sur.index(u), length=len(u))
        for u in (url1, url2)
    ]

    saved = {}

    async def fake_addnew_filter(
        message, chat_id, keyword, text, file_type, file_id, buttons, has_spoiler
    ):
        saved.update(
            {
                "keyword": keyword,
                "text": text,
                "buttons": buttons,
                "file_type": file_type,
            }
        )
        return True

    async def fake_connected(*args, **kwargs):
        return False

    monkeypatch.setattr(cf, "addnew_filter", fake_addnew_filter)
    monkeypatch.setattr(cf, "connected", fake_connected)
    monkeypatch.setattr(cf, "send_message", AsyncMock())
    monkeypatch.setattr(
        "Mikobot.plugins.helper_funcs.chat_status.is_user_admin",
        AsyncMock(return_value=True),
    )

    replied = SimpleNamespace(
        text=reply_body,
        caption=None,
        entities=ents,
        caption_entities=None,
        forum_topic_created=None,
        sticker=None,
        document=None,
        photo=None,
        audio=None,
        voice=None,
        video=None,
        video_note=None,
    )
    msg = MagicMock()
    msg.text = "/filter hi"
    msg.caption = None
    msg.chat = SimpleNamespace(id=-1001, type=ChatType.SUPERGROUP, title="Grp")
    msg.from_user = SimpleNamespace(id=42, first_name="Alice")
    msg.reply_to_message = replied

    await cf.filter_cmd(MagicMock(), msg)

    assert saved["keyword"] == "hi"
    assert saved["text"] == "𝐓𝐄𝐀𝐌 Welcome!"
    assert saved["buttons"] == [
        ("📖 RULES", url1, False, None),
        ("ORDER", url2, True, "success"),
    ]


@pytest.mark.asyncio
async def test_welcome_preview_renders_buttons_and_noformat_stays_raw(monkeypatch):
    from pyrogram.enums import ButtonStyle, ParseMode

    import Mikobot.plugins.welcome as welcome_mod

    buttons = [
        SimpleNamespace(
            name="📖 CLICK HERE TO SEE RULES",
            url="http://t.me/MissRose_bot?start=rules_-1002429397912",
            same_line=False,
            style=None,
        ),
        SimpleNamespace(
            name="TEAM JJK",
            url="http://t.me/TEAM_NETWORK_JJk",
            same_line=False,
            style="primary",
        ),
        SimpleNamespace(
            name="FOLDER",
            url="https://t.me/addlist/gT-JE1s9HZs5OTI1",
            same_line=True,
            style="success",
        ),
    ]
    monkeypatch.setattr(
        welcome_mod.sql,
        "get_welc_pref",
        lambda chat_id: (
            True,
            "*Welcome* {mention}",
            None,
            welcome_mod.sql.Types.BUTTON_TEXT,
        ),
    )
    monkeypatch.setattr(welcome_mod.sql, "get_welc_buttons", lambda chat_id: buttons)
    monkeypatch.setattr(
        "Mikobot.plugins.helper_funcs.chat_status.is_user_admin",
        AsyncMock(return_value=True),
    )

    send_mock = AsyncMock()
    monkeypatch.setattr(welcome_mod, "send", send_mock)

    msg = MagicMock()
    msg.command = ["welcome"]
    msg.chat = SimpleNamespace(id=-1001)
    msg.from_user = SimpleNamespace(id=42)
    msg.reply_text = AsyncMock()

    await welcome_mod.welcome(MagicMock(), msg)

    send_mock.assert_awaited_once()
    args, kwargs = send_mock.await_args
    assert kwargs["clean_source"] is False
    kb = args[2]
    assert kb is not None
    assert len(kb.inline_keyboard) == 2
    assert len(kb.inline_keyboard[1]) == 2
    assert kb.inline_keyboard[1][1].style == ButtonStyle.SUCCESS

    # /welcome noformat keeps raw markdown + reverted buttons without parsing.
    send_mock.reset_mock()
    msg.command = ["welcome", "noformat"]
    msg.reply_text = AsyncMock()

    await welcome_mod.welcome(MagicMock(), msg)

    send_mock.assert_not_awaited()
    raw_call = msg.reply_text.await_args_list[-1]
    assert raw_call.kwargs["parse_mode"] == ParseMode.DISABLED
    assert "buttonurl#primary://" in raw_call.args[0]
    assert "buttonurl#success://" in raw_call.args[0]
