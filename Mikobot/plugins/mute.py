import html
from datetime import datetime, timezone

from pyrogram import filters
from pyrogram.enums import ChatMemberStatus, ParseMode
from pyrogram.errors import ReplyMessageIdInvalid, RPCError
from pyrogram.types import Chat, ChatPermissions, Message

from Mikobot.events import on_message
from Mikobot.logger import LOGGER
from Mikobot.plugins.helper_funcs.chat_status import (
    check_admin,
    connection_status,
    is_user_admin,
)
from Mikobot.plugins.helper_funcs.extraction import extract_user, extract_user_and_text
from Mikobot.plugins.helper_funcs.string_handling import extract_time
from Mikobot.plugins.log_channel import loggable
from Mikobot.utils.parser import mention_html

RESTRICTED_OR_MEMBER = (ChatMemberStatus.RESTRICTED, ChatMemberStatus.MEMBER)
LEFT_OR_BANNED = ("left", "kicked")


async def check_user(user_id: int, client, chat: Chat) -> str | None:
    if not user_id:
        reply = "Mention a user or provide a valid ID."
        return reply

    try:
        await client.get_chat_member(chat.id, user_id)
    except RPCError:
        return "Unable to find this user."

    if user_id == client.me.id:
        reply = "The bot cannot mute itself."
        return reply

    if await is_user_admin(chat, user_id):
        reply = "This user is an admin here."
        return reply

    return None


async def _delete_replied(message: Message) -> None:
    """Remove the offending message for the /d-prefixed variants.

    These are reply-only shortcuts, so without a reply there is nothing to
    delete and the caller should stop before acting on the wrong message.
    """
    cmd = message.command[0].lower() if message.command else ""
    if not cmd.startswith("d"):
        return
    if not message.reply_to_message:
        await message.reply_text("Reply to the message you want deleted.")
        raise _StopCommand
    try:
        await message.reply_to_message.delete()
    except RPCError:
        pass


class _StopCommand(Exception):
    """Raised to abandon a command once its precondition fails."""


@on_message(filters.command(["mute", "dmute", "smute"]), chained=True)
@connection_status
@loggable
@check_admin(permission="can_restrict_members", is_both=True)
async def mute(client, message: Message) -> str:
    chat = message.chat
    user = message.from_user

    try:
        await _delete_replied(message)
    except _StopCommand:
        return ""

    args = message.command[1:] if len(message.command) > 1 else []
    cmd = message.command[0].lower().lstrip("/!.$*+-") if message.command else ""
    silent = cmd == "smute"
    if silent:
        if (
            message.reply_to_message
            and not message.reply_to_message.forum_topic_created
        ):
            try:
                await message.reply_to_message.delete()
            except RPCError:
                pass
        try:
            await message.delete()
        except RPCError:
            pass
    user_id, reason = await extract_user_and_text(message, args)
    reply = await check_user(user_id, client, chat)

    if reply:
        await message.reply_text(reply)
        return ""

    member = await client.get_chat_member(chat.id, user_id)

    log = (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#MUTE\n"
        f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
        f"<b>User:</b> {mention_html(member.user.id, member.user.first_name)}"
    )

    if reason:
        log += f"\n<b>Reason:</b> {html.escape(reason)}"

    if member.status in RESTRICTED_OR_MEMBER:
        chat_permissions = ChatPermissions(can_send_messages=False)
        await client.restrict_chat_member(chat.id, user_id, chat_permissions)
        if not silent:
            sent = await client.send_message(
                chat.id,
                f"Muted <b>{html.escape(member.user.first_name)}</b> with no expiration date.",
                parse_mode=ParseMode.HTML,
                message_thread_id=message.message_thread_id if chat.is_forum else None,
            )
            from Mikobot.plugins.parity_misc import schedule_cleanup

            await schedule_cleanup(sent, "action")
        return log

    else:
        await message.reply_text("This user is already muted.")

    return ""


@on_message(filters.command("unmute"), chained=True)
@connection_status
@loggable
@check_admin(permission="can_restrict_members", is_both=True)
async def unmute(client, message: Message) -> str:
    chat = message.chat
    user = message.from_user

    args = message.command[1:] if len(message.command) > 1 else []
    user_id = await extract_user(message, args)
    if not user_id:
        await message.reply_text(
            "Provide a username to unmute, or reply to the user to unmute.",
        )
        return ""

    member = await client.get_chat_member(chat.id, int(user_id))

    if member.status not in LEFT_OR_BANNED:
        if member.status != ChatMemberStatus.RESTRICTED:
            await message.reply_text("This user already has the right to speak.")
        else:
            chat_permissions = ChatPermissions(
                can_send_messages=True,
                can_invite_users=True,
                can_send_polls=True,
                can_change_info=True,
                can_send_audios=True,
                can_send_documents=True,
                can_send_photos=True,
                can_send_videos=True,
                can_send_video_notes=True,
                can_send_voice_notes=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True,
            )
            try:
                await client.restrict_chat_member(
                    chat.id, int(user_id), chat_permissions
                )
            except RPCError:
                pass
            sent = await client.send_message(
                chat.id,
                f"Unmuted <b>{html.escape(member.user.first_name)}</b>.",
                parse_mode=ParseMode.HTML,
                message_thread_id=message.message_thread_id if chat.is_forum else None,
            )
            from Mikobot.plugins.parity_misc import schedule_cleanup

            await schedule_cleanup(sent, "action")
            return (
                f"<b>{html.escape(chat.title)}:</b>\n"
                f"#UNMUTE\n"
                f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
                f"<b>User:</b> {mention_html(member.user.id, member.user.first_name)}"
            )
    else:
        await message.reply_text(
            "This user is not in the chat. Unmuting them has no effect.",
        )

    return ""


@on_message(filters.command(["tmute", "tempmute", "dtmute"]), chained=True)
@connection_status
@loggable
@check_admin(permission="can_restrict_members", is_both=True)
async def temp_mute(client, message: Message) -> str:
    chat = message.chat
    user = message.from_user

    try:
        await _delete_replied(message)
    except _StopCommand:
        return ""

    args = message.command[1:] if len(message.command) > 1 else []
    user_id, reason = await extract_user_and_text(message, args)
    reply = await check_user(user_id, client, chat)

    if reply:
        await message.reply_text(reply)
        return ""

    member = await client.get_chat_member(chat.id, user_id)

    if not reason:
        await message.reply_text("Specify a mute duration.")
        return ""

    split_reason = reason.split(None, 1)

    time_val = split_reason[0].lower()
    if len(split_reason) > 1:
        reason = split_reason[1]
    else:
        reason = ""

    mutetime = await extract_time(message, time_val)

    if not mutetime:
        return ""

    log = (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#TEMP MUTED\n"
        f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
        f"<b>User:</b> {mention_html(member.user.id, member.user.first_name)}\n"
        f"<b>Time:</b> {time_val}"
    )
    if reason:
        log += f"\n<b>Reason:</b> {html.escape(reason)}"

    try:
        if member.status in RESTRICTED_OR_MEMBER:
            chat_permissions = ChatPermissions(can_send_messages=False)
            until_dt = datetime.fromtimestamp(mutetime, timezone.utc)
            await client.restrict_chat_member(
                chat.id,
                user_id,
                chat_permissions,
                until_date=until_dt,
            )
            sent = await client.send_message(
                chat.id,
                f"Muted <b>{html.escape(member.user.first_name)}</b> for {time_val}.",
                parse_mode=ParseMode.HTML,
                message_thread_id=message.message_thread_id if chat.is_forum else None,
            )
            from Mikobot.plugins.parity_misc import schedule_cleanup

            await schedule_cleanup(sent, "action")
            return log
        else:
            await message.reply_text("This user is already muted.")

    except RPCError as excp:
        if isinstance(excp, ReplyMessageIdInvalid):
            sent = await message.reply_text(f"Muted for {time_val}.")
            from Mikobot.plugins.parity_misc import schedule_cleanup

            await schedule_cleanup(sent, "action")
            return log
        else:
            LOGGER.exception(
                "ERROR muting user %s in chat %s (%s) due to %s",
                user_id,
                chat.title,
                chat.id,
                excp,
            )
            await message.reply_text("Unable to mute that user.")

    return ""


__help__ = """
➠ *Admins only:*

» /mute <userhandle>: Silence a user. Also works as a reply to mute the replied-to user.

» /tmute <userhandle> x(m/h/d): Mute a user for a set time, by handle or reply. `m` = `minutes`, `h` = `hours`, `d` = `days`.
» /smute <userhandle>: Silently mute a user. Deletes the command and sends no chat reply.
» /dmute <userhandle>: Delete the replied message and mute the user. Must be a reply.
» /dtmute <userhandle> x(m/h/d): Delete the replied message and mute the user temporarily.

» /unmute <userhandle>: Unmute a user. Also works as a reply to unmute the replied-to user.
"""

__mod_name__ = "Mute"
