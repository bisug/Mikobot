from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from pyrogram.enums import ChatMemberStatus, ChatType
from pyrogram.types import Chat, Message, User

from Mikobot.plugins import info

USER_ID = 7804972365


def _user_chat(bio):
    user = MagicMock()
    user.id = USER_ID
    user.type = ChatType.PRIVATE
    user.first_name = "TestUser"
    user.last_name = None
    user.username = "testuser"
    user.bio = bio
    user.photo = None
    return user


def _info_message(chat, command):
    message = MagicMock(spec=Message)
    message.chat = chat
    message.command = command
    message.from_user = User(
        id=USER_ID, is_bot=False, first_name="TestUser", username="testuser"
    )
    message.reply_to_message = None
    message.reply_text = AsyncMock()
    return message


async def test_info_in_private_chat_does_not_call_get_chat_member():
    client = AsyncMock()
    client.get_chat.return_value = _user_chat("Hello")

    # In private chat, get_chat_member would raise ValueError if called
    client.get_chat_member.side_effect = ValueError(
        f'The chat_id "{USER_ID}" belongs to a user'
    )

    message = _info_message(Chat(id=USER_ID, type=ChatType.PRIVATE), ["info"])

    with patch("Mikobot.plugins.info.is_approved", return_value=False):
        await info.info(client, message)

    client.get_chat_member.assert_not_called()
    assert message.reply_text.called


async def test_info_in_group_calls_get_chat_member():
    client = AsyncMock()
    client.get_chat.return_value = _user_chat(None)

    member = MagicMock(status=ChatMemberStatus.ADMINISTRATOR, custom_title="Boss")
    client.get_chat_member.return_value = member

    message = _info_message(
        Chat(id=-1001234567890, type=ChatType.SUPERGROUP),
        ["info", str(USER_ID)],
    )

    with patch("Mikobot.plugins.info.is_approved", return_value=True):
        await info.info(client, message)

    client.get_chat_member.assert_called_once_with(-1001234567890, USER_ID)
    sent_text = message.reply_text.call_args[0][0]
    assert "<b>Admin Title:</b> Boss" in sent_text
    assert "<b>Approved:</b> This user is approved in this chat." in sent_text


async def test_info_rich_user_details_and_bio_quote():
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from pyrogram.enums import ButtonStyle, UserStatus

    client = AsyncMock()
    chat_obj = _user_chat("Likes <anime> & code")
    chat_obj.dc_id = 5
    chat_obj.birthday = SimpleNamespace(day=12, month=7, year=2000)
    chat_obj.personal_channel = SimpleNamespace(
        id=-10099, title="Updates <1>", username="updates_chan"
    )
    chat_obj.gift_count = 3
    chat_obj.rating = SimpleNamespace(level=7)
    chat_obj.common_chats = 4
    client.get_chat.return_value = chat_obj

    user_obj = SimpleNamespace(
        id=USER_ID,
        is_bot=False,
        is_premium=True,
        is_verified=False,
        is_scam=False,
        is_fake=False,
        is_support=False,
        is_deleted=False,
        is_restricted=True,
        dc_id=5,
        language_code="en",
        status=UserStatus.OFFLINE,
        last_online_date=datetime(2026, 12, 1, 10, 30, tzinfo=UTC),
        usernames=[
            SimpleNamespace(username="testuser"),
            SimpleNamespace(username="altname"),
        ],
        restrictions=[SimpleNamespace(platform="ios", reason="test reason")],
        verification_status=None,
    )
    client.get_users.return_value = user_obj

    member = MagicMock(
        status=ChatMemberStatus.ADMINISTRATOR,
        custom_title="Boss",
        joined_date=datetime(2025, 1, 15, 8, 0, tzinfo=UTC),
        privileges=SimpleNamespace(
            can_ban_users=False, can_delete_messages=True, can_pin_messages=True
        ),
    )
    client.get_chat_member.return_value = member

    message = _info_message(
        Chat(id=-1001234567890, type=ChatType.SUPERGROUP),
        ["info", "https://t.me/testuser"],
    )

    with (
        patch("Mikobot.plugins.info.get_user_id", return_value=USER_ID),
        patch("Mikobot.plugins.info.is_approved", return_value=True),
        patch("Mikobot.plugins.info.warns_sql.get_warns", return_value=(2, ["spam"])),
        patch(
            "Mikobot.plugins.info.warns_sql.get_warn_setting", return_value=(3, False)
        ),
    ):
        await info.info(client, message)

    sent_text = message.reply_text.call_args[0][0]
    kwargs = message.reply_text.call_args[1]
    assert "<b><u>👤 User Information</u></b>" in sent_text
    assert (
        "<b>📝 Bio:</b>\n<blockquote>Likes &lt;anime&gt; &amp; code</blockquote>"
        in sent_text
    )
    assert "<code>DC-5</code>" in sent_text
    assert "<code>@altname</code>" in sent_text
    assert "<code>12/07/2000</code>" in sent_text
    assert '<tg-time unix="' in sent_text
    assert "<tg-spoiler>[ios] test reason</tg-spoiler>" in sent_text
    assert "<code>2/3</code>" in sent_text
    assert "Delete Messages, Pin Messages" in sent_text
    kb = kwargs["reply_markup"].inline_keyboard[0]
    assert kb[0].style == ButtonStyle.PRIMARY
    assert kb[0].url == "https://t.me/testuser"
    assert kb[1].style == ButtonStyle.SUCCESS
    assert kb[1].url == "https://t.me/updates_chan"


async def test_info_long_bio_uses_expandable_quote_and_channel_details():
    from types import SimpleNamespace

    client = AsyncMock()
    long_bio = "Line 1\nLine 2\nLine 3\nLine 4\nLine 5"
    chat_obj = _user_chat(long_bio)
    client.get_chat.return_value = chat_obj
    client.get_users.return_value = None

    message = _info_message(Chat(id=USER_ID, type=ChatType.PRIVATE), ["info"])
    with patch("Mikobot.plugins.info.is_approved", return_value=False):
        await info.info(client, message)

    sent_text = message.reply_text.call_args[0][0]
    assert "<blockquote expandable>Line 1\nLine 2" in sent_text

    # Channel / Forum info
    channel_obj = SimpleNamespace(
        id=-100555,
        type=ChatType.CHANNEL,
        title="News & Updates",
        username="news_chan",
        dc_id=2,
        members_count=12500,
        level=4,
        boosts_applied=18,
        description="Channel desc > test",
        linked_chat=SimpleNamespace(id=-100666, title="Chat", username="news_chat"),
        has_protected_content=True,
        photo=None,
    )
    client.get_chat.return_value = channel_obj
    chan_msg = _info_message(
        Chat(id=USER_ID, type=ChatType.PRIVATE), ["info", "-100555"]
    )
    await info.info(client, chan_msg)

    chan_text = chan_msg.reply_text.call_args[0][0]
    assert "<b><u>📢 Channel Information</u></b>" in chan_text
    assert "News &amp; Updates" in chan_text
    assert "<code>12,500</code>" in chan_text
    assert "Level <code>4</code> (<code>18</code> boosts)" in chan_text
    assert (
        "<b>📝 Description:</b>\n<blockquote>Channel desc &gt; test</blockquote>"
        in chan_text
    )
