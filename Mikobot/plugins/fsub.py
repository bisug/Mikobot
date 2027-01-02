import asyncio
from time import perf_counter

from cachetools import TTLCache
from pyrogram import StopPropagation, filters
from pyrogram.enums import ButtonStyle, ChatMemberStatus, ChatType, ParseMode
from pyrogram.errors import ChatAdminRequired, UserNotParticipant
from pyrogram.types import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup

from Database.sql import fsub_sql as db
from Mikobot import BOT_ID, OWNER_ID, app
from Mikobot import SUDO_USERS as DEVS
from Mikobot.events import on_callback, on_message, register
from Mikobot.logger import LOGGER
from Mikobot.plugins.helper_funcs.chat_status import get_chat_administrators
from Mikobot.utils.can_restrict import has_restrict_rights

F_SUBSCRIBE_COMMAND = r"/(fsub|Fsub|forcesubscribe|Forcesub|forcesub|Forcesubscribe)"
FORCESUBSCRIBE_ON = {"on", "yes", "y"}
FORCESUBSCRIBE_OFF = {"off", "no", "n"}
MEMBERSHIP_CACHE = TTLCache(maxsize=20_000, ttl=45, timer=perf_counter)


async def participant_check(client, channel, user_id, *, fresh: bool = False):
    """Return True/False when membership is known, or None when it cannot be verified."""
    key = (str(channel).lower(), int(user_id))
    if not fresh:
        cached = MEMBERSHIP_CACHE.get(key)
        if cached is not None:
            return cached
    try:
        await client.get_chat_member(channel, int(user_id))
    except UserNotParticipant:
        MEMBERSHIP_CACHE[key] = False
        return False
    except ChatAdminRequired:
        LOGGER.warning(
            "Cannot check channel %s membership for user %s: bot lacks access",
            channel,
            user_id,
        )
        return None
    except Exception:
        LOGGER.exception(
            "Unable to check channel %s membership for user %s", channel, user_id
        )
        return None
    else:
        MEMBERSHIP_CACHE[key] = True
        return True


@register(pattern=rf"^{F_SUBSCRIBE_COMMAND} ?(.*)")
async def force_subscribe(message):
    if message.chat.type == ChatType.PRIVATE:
        return
    if not message.from_user:
        return await message.reply_text("Only users can configure force subscribe.")
    if message.chat.type in {ChatType.GROUP, ChatType.SUPERGROUP}:
        admins = await get_chat_administrators(message.chat.id)
        member = admins.get(message.from_user.id)
        if member is None or member.status not in {
            ChatMemberStatus.OWNER,
            ChatMemberStatus.ADMINISTRATOR,
        }:
            return await message.reply_text("You need to be an admin to do this.")
        if member.status != ChatMemberStatus.OWNER:
            return await message.reply_text(
                "Group creator required.\nOnly the group creator can do that."
            )
    parts = message.text.split(None, 1)
    channel = parts[1] if len(parts) > 1 else None
    if not channel:
        chat_db = await asyncio.to_thread(db.fs_settings, message.chat.id)
        if not chat_db:
            await message.reply_text("Force subscribe is disabled in this chat.")
        else:
            await message.reply_text(
                f"Force subscribe is enabled. Members must join @{chat_db['channel']} to speak here."
            )
        return
    if channel.lower() in FORCESUBSCRIBE_ON:
        return await message.reply_text("Please specify the channel username.")
    if channel.lower() in FORCESUBSCRIBE_OFF:
        await asyncio.to_thread(db.disapprove, message.chat.id)
        return await message.reply_text(
            "<b>Force subscribe is disabled.</b>",
            parse_mode=ParseMode.HTML,
        )
    try:
        channel_entity = await app.get_chat(channel)
    except Exception:
        return await message.reply_text("Invalid channel username provided.")
    username = getattr(channel_entity, "username", None)
    if not username or channel_entity.type != ChatType.CHANNEL:
        return await message.reply_text("That's not a valid channel.")
    if not await participant_check(app, username, BOT_ID, fresh=True):
        return await message.reply_text(
            "<b>Not an admin in the channel</b>\n"
            f'The bot is not an admin in the <a href="https://t.me/{username}">channel</a>. '
            "Add the bot as an admin to enable force subscribe.",
            parse_mode=ParseMode.HTML,
        )
    await asyncio.to_thread(db.add_channel, message.chat.id, str(username))
    await message.reply_text(f"Force subscribe is enabled for @{username}.")


@on_message(filters.group & filters.incoming, chained=True)
async def force_subscribe_new_message(client, message):
    settings = await asyncio.to_thread(db.fs_settings, message.chat.id)
    if not settings:
        return
    if (
        not message.from_user
        or message.from_user.id in DEVS
        or message.from_user.id == OWNER_ID
    ):
        return
    try:
        admins = await get_chat_administrators(message.chat.id, client)
        if not admins:
            return
        sender = admins.get(message.from_user.id)
        if sender and sender.status in {
            ChatMemberStatus.OWNER,
            ChatMemberStatus.ADMINISTRATOR,
        }:
            return
    except Exception:
        LOGGER.exception("Unable to check force-subscribe sender privileges")
        return
    try:
        bot_id = getattr(getattr(client, "me", None), "id", None) or BOT_ID
        bot_member = admins.get(bot_id)
        if not bot_member or not has_restrict_rights(bot_member):
            return
    except Exception:
        LOGGER.exception(
            "Unable to check bot privileges for force-subscribe chat %s",
            message.chat.id,
        )
        return
    channel = settings["channel"]
    is_member = await participant_check(client, channel, message.from_user.id)
    if is_member is not False:
        return
    name = message.from_user.first_name.replace("<", "&lt;").replace(">", "&gt;")
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Join Channel",
                    url=f"https://t.me/{channel}",
                    style=ButtonStyle.SUCCESS,
                ),
                InlineKeyboardButton(
                    text="Unmute Me",
                    callback_data=f"fs_{message.from_user.id}",
                    style=ButtonStyle.SUCCESS,
                ),
            ]
        ]
    )
    await message.reply_text(
        f'<b><a href="tg://user?id={message.from_user.id}">{name}</a></b>, you have <b>not subscribed</b> to the <b><a href="https://t.me/{channel}">channel</a></b>. Join it and press the button below to unmute yourself.',
        reply_markup=markup,
        parse_mode=ParseMode.HTML,
    )
    await client.restrict_chat_member(
        message.chat.id, message.from_user.id, ChatPermissions(can_send_messages=False)
    )
    raise StopPropagation


@on_callback(filters.regex(r"^fs_(\d+)$"))
async def unmute_force_subscribe(client, callback):
    user_id = int(callback.matches[0].group(1))
    if callback.from_user.id != user_id:
        return await callback.answer("This is not meant for you.", show_alert=True)
    settings = await asyncio.to_thread(db.fs_settings, callback.message.chat.id)
    if not settings:
        return await callback.answer("Force subscribe is disabled.", show_alert=True)
    channel = settings["channel"]
    is_member = await participant_check(client, channel, user_id, fresh=True)
    if is_member is None:
        return await callback.answer(
            "I couldn't verify channel membership right now. Try again in a moment.",
            show_alert=True,
        )
    if not is_member:
        return await callback.answer(
            "Join the channel first to be unmuted.", show_alert=True
        )

    chat = callback.message.chat
    permissions = getattr(chat, "permissions", None)
    if permissions is None:
        try:
            permissions = (await client.get_chat(chat.id)).permissions
        except Exception:
            permissions = None
    if permissions is None:
        permissions = ChatPermissions(
            can_send_messages=True,
            can_send_media_messages=True,
            can_send_other_messages=True,
            can_add_web_page_previews=True,
            can_send_polls=True,
            can_invite_users=True,
            can_pin_messages=False,
            can_change_info=False,
        )

    try:
        await client.restrict_chat_member(chat.id, user_id, permissions)
    except Exception:
        LOGGER.exception("Failed to unmute user %s in chat %s", user_id, chat.id)
        return await callback.answer(
            "I couldn't unmute you. Try again.", show_alert=True
        )
    await callback.answer("You are unmuted.")
    await callback.message.delete()


__mod_name__ = "F-SUB"


def __migrate__(old_chat_id, new_chat_id):
    db.migrate_chat(old_chat_id, new_chat_id)


__help__ = r"""
Force subscribe mutes members who have not joined your channel until they subscribe. When active, the bot mutes unsubscribed members and offers an unmute button. Pressing the button lifts the mute.

Setup:
- Only the group creator can configure force subscribe.
- Add the bot as an admin in your group.
- Add the bot as an admin in your channel.

Commands:
/fsub <channel\_username>: Set the channel and enable force subscribe.
/fsub: Show the current settings.
/fsub off: Disable force subscribe.

After disabling force subscribe, set it again with /fsub <channel\_username> to take effect.
"""
