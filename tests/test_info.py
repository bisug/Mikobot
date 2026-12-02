from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from pyrogram import raw
from pyrogram.enums import ButtonStyle, ChatMemberStatus, ChatType, UserStatus
from pyrogram.errors import RPCError
from pyrogram.types import (
    Chat,
    EphemeralMessageParameters,
    InputRichBlockBlockQuotation,
    InputRichBlockButtons,
    InputRichBlockDetails,
    InputRichBlockDivider,
    InputRichBlockExpandableBlockQuotation,
    InputRichBlockFooter,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    Message,
    User,
)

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
    client.send_rich_message.assert_awaited_once()
    kwargs = client.send_rich_message.call_args.kwargs
    assert isinstance(kwargs["rich_message"], InputRichMessage)
    assert isinstance(
        kwargs["ephemeral_message_parameters"], EphemeralMessageParameters
    )
    assert kwargs["ephemeral_message_parameters"].receiver_user_id == USER_ID


async def test_info_in_group_rich_ephemeral_and_serialization():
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

    user_obj = User(
        id=USER_ID,
        is_bot=False,
        is_premium=True,
        is_restricted=True,
        dc_id=5,
        language_code="en",
        status=UserStatus.OFFLINE,
        last_online_date=datetime(2026, 12, 1, 10, 30, tzinfo=UTC),
        first_name="TestUser",
        username="testuser",
    )
    user_obj.restrictions = [SimpleNamespace(platform="ios", reason="test reason")]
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

    client.get_chat_member.assert_called_once_with(-1001234567890, USER_ID)
    client.send_rich_message.assert_awaited_once()
    kwargs = client.send_rich_message.call_args.kwargs
    assert kwargs["ephemeral_message_parameters"].receiver_user_id == USER_ID

    rich_msg: InputRichMessage = kwargs["rich_message"]
    block_types = [type(b) for b in rich_msg.blocks]
    assert InputRichBlockSectionHeading in block_types
    assert InputRichBlockTable in block_types
    assert InputRichBlockDivider in block_types
    assert InputRichBlockBlockQuotation in block_types
    assert InputRichBlockDetails in block_types
    assert InputRichBlockButtons in block_types
    assert InputRichBlockFooter in block_types

    quote_block = next(
        b for b in rich_msg.blocks if isinstance(b, InputRichBlockBlockQuotation)
    )
    assert quote_block.blocks[0].text == "Likes <anime> & code"

    buttons_block = next(
        b for b in rich_msg.blocks if isinstance(b, InputRichBlockButtons)
    )
    assert buttons_block.buttons[0].copy_text.text == str(USER_ID)
    assert buttons_block.buttons[1].style == ButtonStyle.PRIMARY
    assert buttons_block.buttons[1].url == "https://t.me/testuser"
    assert buttons_block.buttons[2].style == ButtonStyle.SUCCESS
    assert buttons_block.buttons[2].url == "https://t.me/updates_chan"

    # Verify full Kurigram TL serialization succeeds without type errors.
    fake_peer_client = AsyncMock()
    fake_peer_client.resolve_peer = AsyncMock(
        return_value=raw.types.InputPeerUser(user_id=USER_ID, access_hash=0)
    )
    raw_rich = await rich_msg.write(client=fake_peer_client, chat_id=-1001234567890)
    assert isinstance(raw_rich, raw.types.InputRichMessage)


async def test_info_html_fallback_and_expandable_bio_quote():
    client = AsyncMock()
    long_bio = "Line 1\nLine 2\nLine 3\nLine 4\nLine 5"
    client.get_chat.return_value = _user_chat(long_bio)
    client.get_users.return_value = None
    client.send_rich_message.side_effect = RPCError("RICH_UNSUPPORTED")
    client.send_message.side_effect = RPCError("EPHEM_UNSUPPORTED")

    member = MagicMock(status=ChatMemberStatus.ADMINISTRATOR, custom_title="Boss")
    client.get_chat_member.return_value = member

    message = _info_message(
        Chat(id=-1001234567890, type=ChatType.SUPERGROUP),
        ["info", str(USER_ID)],
    )

    with patch("Mikobot.plugins.info.is_approved", return_value=True):
        await info.info(client, message)

    sent_text = message.reply_text.call_args[0][0]
    assert "<b>Admin Title:</b> Boss" in sent_text
    assert "<b>Approved:</b> This user is approved in this chat." in sent_text
    assert "<blockquote expandable>Line 1\nLine 2" in sent_text


async def test_info_expandable_rich_quote_and_channel_details():
    client = AsyncMock()
    client.get_chat.return_value = _user_chat("Line 1\nLine 2\nLine 3\nLine 4\nLine 5")
    client.get_users.return_value = None

    message = _info_message(Chat(id=USER_ID, type=ChatType.PRIVATE), ["info"])
    with patch("Mikobot.plugins.info.is_approved", return_value=False):
        await info.info(client, message)

    rich_msg = client.send_rich_message.call_args.kwargs["rich_message"]
    assert any(
        isinstance(b, InputRichBlockExpandableBlockQuotation) for b in rich_msg.blocks
    )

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
    client.reset_mock()
    client.get_chat.return_value = channel_obj
    chan_msg = _info_message(
        Chat(id=-1001234567890, type=ChatType.SUPERGROUP), ["info", "-100555"]
    )
    await info.info(client, chan_msg)

    chan_rich = client.send_rich_message.call_args.kwargs["rich_message"]
    assert isinstance(chan_rich.blocks[0], InputRichBlockSectionHeading)
    assert any(isinstance(b, InputRichBlockBlockQuotation) for b in chan_rich.blocks)
    buttons_block = next(
        b for b in chan_rich.blocks if isinstance(b, InputRichBlockButtons)
    )
    assert buttons_block.buttons[1].url == "https://t.me/news_chan"
    assert buttons_block.buttons[2].url == "https://t.me/news_chat"
