from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from pyrogram.enums import ChatType
from pyrogram.errors import RPCError
from pyrogram.types import EphemeralMessageParameters

from Mikobot.utils.consts import ChatID
from Mikobot.utils.ephemeral import (
    edit_ephemeral_or_reply,
    ephemeral_params_for,
    send_ephemeral,
)


def _group_msg(uid: int = 42, *, cmd: list[str] | None = None, text: str = "/id"):
    msg = MagicMock()
    msg.id = 100
    msg.ephemeral_message_id = None
    msg.message_thread_id = None
    msg.text = text
    msg.command = cmd or text.lstrip("/").split()
    msg.link = "https://t.me/c/1234/100"
    msg.chat = SimpleNamespace(
        id=-1001234, type=ChatType.SUPERGROUP, title="Grp", username="grpchat"
    )
    msg.from_user = SimpleNamespace(
        id=uid, is_bot=False, first_name="Alice", mention="Alice"
    )
    msg.reply_to_message = None
    msg.forward_origin = None
    msg.reply_text = AsyncMock()
    msg.reply_photo = AsyncMock()
    msg.reply_document = AsyncMock()
    return msg


def test_ephemeral_params_for_filters_private_bots_and_service_ids():
    pm_msg = _group_msg()
    pm_msg.chat = SimpleNamespace(id=42, type=ChatType.PRIVATE)
    assert ephemeral_params_for(pm_msg) is None
    assert ephemeral_params_for(
        pm_msg, allow_private=True
    ) == EphemeralMessageParameters(receiver_user_id=42)

    for bad_id in (ChatID.FAKE_CHANNEL, ChatID.ANONYMOUS_ADMIN, ChatID.SERVICE_CHAT):
        bad_msg = _group_msg(uid=bad_id)
        assert ephemeral_params_for(bad_msg) is None

    bot_msg = _group_msg()
    bot_msg.from_user.is_bot = True
    assert ephemeral_params_for(bot_msg) is None


async def test_send_ephemeral_fallback_and_edit_ephemeral():
    msg = _group_msg()
    client = AsyncMock()
    client.send_message.side_effect = RPCError("UNSUPPORTED")

    await send_ephemeral(msg, "Fallback text", client=client)
    msg.reply_text.assert_awaited_once_with("Fallback text")

    query = MagicMock()
    query.from_user = SimpleNamespace(id=42)
    query.message = SimpleNamespace(
        id=0,
        ephemeral_message_id=777,
        chat=SimpleNamespace(id=-1001234),
        receiver_user=SimpleNamespace(id=42),
        edit_text=AsyncMock(),
    )
    client.reset_mock()
    await edit_ephemeral_or_reply(query, "Updated", client=client)
    client.edit_ephemeral_message_text.assert_awaited_once_with(
        -1001234, 42, 777, text="Updated"
    )
    query.message.edit_text.assert_not_awaited()


async def test_id_ping_and_admincache_send_ephemerally():
    from pyrogram import raw
    from pyrogram.types import (
        InputRichBlockButtons,
        InputRichBlockTable,
        InputRichMessage,
    )

    from Mikobot.plugins import admin, extra, ping

    client = AsyncMock()
    msg = _group_msg(cmd=["id"], text="/id")
    await extra._id(client, msg)

    client.send_rich_message.assert_awaited_once()
    kwargs = client.send_rich_message.await_args.kwargs
    assert isinstance(
        kwargs["ephemeral_message_parameters"], EphemeralMessageParameters
    )
    assert kwargs["ephemeral_message_parameters"].receiver_user_id == 42
    rich_msg: InputRichMessage = kwargs["rich_message"]
    assert any(isinstance(b, InputRichBlockTable) for b in rich_msg.blocks)
    btns = next(b for b in rich_msg.blocks if isinstance(b, InputRichBlockButtons))
    assert btns.buttons[0].copy_text.text == "42"
    raw_rich = await rich_msg.write(client=AsyncMock())
    assert isinstance(raw_rich, raw.types.InputRichMessage)

    # /ping updates ephemeral placeholder with rich Pong card.
    client.reset_mock()
    ping_msg = _group_msg(cmd=["ping"], text="/ping")
    ephem_sent = SimpleNamespace(
        id=0,
        ephemeral_message_id=555,
        chat=ping_msg.chat,
        receiver_user=SimpleNamespace(id=42),
        edit_text=AsyncMock(),
    )
    client.send_message.return_value = ephem_sent
    await ping.ping(client, ping_msg)

    client.edit_ephemeral_message_text.assert_awaited_once()
    assert client.edit_ephemeral_message_text.await_args.args[:3] == (-1001234, 42, 555)
    assert isinstance(
        client.edit_ephemeral_message_text.await_args.kwargs["rich_message"],
        InputRichMessage,
    )

    # /admincache sends ephemeral confirmation.
    client.reset_mock()
    cache_msg = _group_msg(cmd=["admincache"], text="/admincache")
    with patch.object(admin, "_forget_admins"):
        await admin.refresh_admin(client, cache_msg)
    client.send_message.assert_awaited_once()
    assert client.send_message.await_args.args[1] == "Admin list refreshed."


async def test_rich_message_path_is_opt_in(monkeypatch):
    from pyrogram.types import InputRichMessage

    from Mikobot.utils import ephemeral as ephemeral_utils

    monkeypatch.setattr(ephemeral_utils, "RICH_MESSAGES", False)
    client = AsyncMock()
    card = InputRichMessage(blocks=[])

    assert (
        await ephemeral_utils.send_ephemeral_rich(
            _group_msg(), card, client=client
        )
        is None
    )
    client.send_rich_message.assert_not_awaited()

    sent = SimpleNamespace(
        id=100,
        ephemeral_message_id=None,
        chat=SimpleNamespace(id=-1001234),
        edit_text=AsyncMock(),
    )
    await ephemeral_utils.edit_ephemeral_or_reply(
        sent, "Plain text", client=client, rich_message=card
    )
    sent.edit_text.assert_awaited_once()
    assert "rich_message" not in sent.edit_text.await_args.kwargs


async def test_group_help_and_callback_use_ephemeral():
    import Mikobot.__main__ as main

    client = AsyncMock()
    msg = _group_msg(cmd=["help"], text="/help")
    await main.get_help(client, msg)

    client.send_message.assert_awaited_once()
    assert isinstance(
        client.send_message.await_args.kwargs["ephemeral_message_parameters"],
        EphemeralMessageParameters,
    )

    query = MagicMock()
    query.data = "extra_command_handler"
    query.from_user = SimpleNamespace(id=42)
    query.answer = AsyncMock()
    query.message = SimpleNamespace(
        id=0,
        ephemeral_message_id=999,
        chat=SimpleNamespace(id=-1001234),
        receiver_user=SimpleNamespace(id=42),
        edit_text=AsyncMock(),
    )
    client.reset_mock()
    await main.extra_command_callback(client, query)
    client.edit_ephemeral_message_text.assert_awaited_once()
    assert client.edit_ephemeral_message_text.await_args.args[:3] == (-1001234, 42, 999)


async def test_rich_cards_for_fedinfo_stats_warns_lists_and_rules():
    from pyrogram.types import (
        InputRichBlockBlockQuotation,
        InputRichBlockDetails,
        InputRichBlockTable,
        InputRichMessage,
    )

    from Mikobot.plugins import (
        blacklist,
        cust_filters,
        feds,
        info,
        locks,
        notes,
        rules,
        warns,
    )

    client = AsyncMock()

    # /fedinfo
    fed_msg = _group_msg(cmd=["fedinfo"], text="/fedinfo")
    with (
        patch.object(feds.sql, "get_fed_id", return_value="fed-1"),
        patch.object(
            feds.sql, "get_fed_info", return_value={"fname": "TestFed", "owner": 7}
        ),
        patch.object(feds, "is_user_fed_admin", return_value=True),
        patch.object(feds.sql, "all_fed_users", return_value=[7]),
        patch.object(feds.sql, "get_all_fban_users", return_value=[1, 2]),
        patch.object(feds.sql, "all_fed_chats", return_value=[-1001]),
    ):
        client.get_chat.return_value = SimpleNamespace(
            id=7, first_name="Owner", last_name=None
        )
        await feds.fed_info(client, fed_msg)
    assert isinstance(
        client.send_rich_message.await_args.kwargs["rich_message"], InputRichMessage
    )

    # /stats
    client.reset_mock()
    stats_msg = _group_msg(cmd=["stats"], text="/stats")
    with (
        patch(
            "Mikobot.__main__.STATS", [SimpleNamespace(__stats__=lambda: "• 10 users")]
        ),
        patch(
            "Mikobot.plugins.helper_funcs.chat_status.is_sudo_plus", return_value=True
        ),
    ):
        await info.stats(client, stats_msg)
    assert any(
        isinstance(b, InputRichBlockDetails)
        for b in client.send_rich_message.await_args.kwargs["rich_message"].blocks
    )

    # /warnings
    client.reset_mock()
    warn_msg = _group_msg(cmd=["warnings"], text="/warnings")
    with (
        patch.object(warns.sql, "get_warn_setting", return_value=(3, False)),
        patch.object(warns.sql, "get_warn_mode", return_value=("ban", 0)),
        patch.object(warns.sql, "get_warn_time", return_value=600),
    ):
        await warns.warn_config(client, warn_msg)
    assert any(
        isinstance(b, InputRichBlockTable)
        for b in client.send_rich_message.await_args.kwargs["rich_message"].blocks
    )

    # /filters, /notes, /blacklist, /locks
    client.reset_mock()
    with (
        patch.object(cust_filters, "connected", AsyncMock(return_value=False)),
        patch.object(cust_filters.sql, "get_chat_triggers", return_value=["hi", "bye"]),
    ):
        await cust_filters.list_handlers(
            client, _group_msg(cmd=["filters"], text="/filters")
        )
    assert isinstance(
        client.send_rich_message.await_args.kwargs["rich_message"], InputRichMessage
    )

    client.reset_mock()
    with patch.object(
        notes.sql, "get_all_chat_notes", return_value=[SimpleNamespace(name="rules")]
    ):
        await notes.list_notes(client, _group_msg(cmd=["notes"], text="/notes"))
    assert isinstance(
        client.send_rich_message.await_args.kwargs["rich_message"], InputRichMessage
    )

    client.reset_mock()
    with (
        patch.object(blacklist, "connected", AsyncMock(return_value=False)),
        patch.object(blacklist.sql, "get_chat_blacklist", return_value=["spam"]),
    ):
        await blacklist.blacklist(
            client, _group_msg(cmd=["blacklist"], text="/blacklist")
        )
    assert isinstance(
        client.send_rich_message.await_args.kwargs["rich_message"], InputRichMessage
    )

    client.reset_mock()
    with (
        patch.object(locks, "connected", AsyncMock(return_value=False)),
        patch.object(
            locks,
            "build_lock_message",
            AsyncMock(
                return_value="*Current locks in this chat:*\n • sticker = `True`"
            ),
        ),
    ):
        await locks.list_locks(client, _group_msg(cmd=["locks"], text="/locks"))
    assert isinstance(
        client.send_rich_message.await_args.kwargs["rich_message"], InputRichMessage
    )

    # /rules in PM uses rich quote
    client.reset_mock()
    client.get_chat.return_value = SimpleNamespace(id=-1001234, title="Grp")
    with patch.object(rules.sql, "get_rules", return_value="*Be kind*"):
        await rules.send_rules(
            client, _group_msg(cmd=["rules"], text="/rules"), -1001234, from_pm=True
        )
    assert any(
        isinstance(b, InputRichBlockBlockQuotation)
        for b in client.send_rich_message.await_args.kwargs["rich_message"].blocks
    )
