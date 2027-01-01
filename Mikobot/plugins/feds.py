import ast
import asyncio
import csv
import html
import json
import re
import time
import uuid
from io import BytesIO

from pyrogram import filters
from pyrogram.enums import (
    ButtonStyle,
    ChatMemberStatus,
    ChatType,
    MessageEntityType,
    ParseMode,
)
from pyrogram.errors import RPCError
from pyrogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy.exc import SQLAlchemyError

import Database.sql.feds_sql as sql
from Database.sql import toggle_sql
from Database.sql.userinfo_sql import get_user_info
from Mikobot import (
    EVENT_LOGS,
    OWNER_ID,
    SUDO_USERS,
    SUPPORT_CHAT,
    app,
    chat_data,
)
from Mikobot.events import on_callback, on_message
from Mikobot.logger import LOGGER
from Mikobot.plugins.disable import disableable
from Mikobot.plugins.helper_funcs.alternate import send_message
from Mikobot.plugins.helper_funcs.chat_status import check_admin, is_user_admin
from Mikobot.plugins.helper_funcs.extraction import (
    extract_unt_fedban,
    extract_user,
    extract_user_fban,
)
from Mikobot.plugins.helper_funcs.string_handling import markdown_parser
from Mikobot.utils.consts import ChatID
from Mikobot.utils.parser import mention_html, mention_markdown

_FED_ERRORS = {
    "USER_ADMIN_INVALID",
    "CHAT_INVALID",
    "RIGHT_FORBIDDEN",
    "CHAT_ADMIN_REQUIRED",
    "USER_NOT_PARTICIPANT",
    "CHANNEL_PRIVATE",
    "CHAT_WRITE_FORBIDDEN",
}

FBAN_ERRORS = _FED_ERRORS | {
    "PEER_ID_INVALID",
    "USER_CREATOR",
    "ADMIN_RANK_INVALID",
}

UNFBAN_ERRORS = _FED_ERRORS | {
    "CHANNEL_INVALID",
    "USER_INVALID",
}


def _fed_error_text(excp: Exception) -> str:
    return str(
        getattr(excp, "message", None) or getattr(excp, "value", None) or excp
    ).lower()


def _matches_fed_error(excp: Exception, error_set: set[str]) -> bool:
    ident = getattr(excp, "ID", None)
    if ident in error_set:
        return True
    err_str = _fed_error_text(excp)
    return any(name.lower() in err_str for name in error_set)


def _is_user_id_invalid(excp: Exception) -> bool:
    if getattr(excp, "ID", None) == "USER_INVALID":
        return True
    err_str = _fed_error_text(excp)
    return "user_invalid" in err_str or "invalid user" in err_str


def _fed_notice(
    header, fed_name, admin_mention, user_target, user_id, reason=None
) -> str:
    text = (
        f"<b>{header}</b>"
        "\n<b>Federation:</b> {}"
        "\n<b>Federation Admin:</b> {}"
        "\n<b>User:</b> {}"
        "\n<b>User ID:</b> <code>{}</code>"
    )
    args = [fed_name, admin_mention, user_target, user_id]
    if reason is not None:
        text += "\n<b>Reason:</b> {}"
        args.append(reason)
    return text.format(*args)


async def _notify(client, chat_id, text: str, **kwargs) -> None:
    """Send a federation notice without letting a blocked PM abort a ban sweep."""
    try:
        await client.send_message(chat_id, text, **kwargs)
    except RPCError:
        LOGGER.warning("Could not send federation notice to %s", chat_id)


@on_message(filters.command("newfed"), chained=True)
async def new_fed(client, message: Message):
    chat = message.chat
    user = message.from_user
    if chat.type != ChatType.PRIVATE:
        await message.reply_text(
            "Federations can only be created by privately messaging me.",
        )
        return
    raw_args = message.text.split(None, 1)
    if len(raw_args) < 2 or not raw_args[1].strip():
        await send_message(
            message,
            "Please write the name of the federation!",
        )
        return
    fednam = raw_args[1].strip()
    if fednam != "":
        fed_id = str(uuid.uuid4())
        fed_name = fednam
        LOGGER.info(fed_id)

        x = sql.new_fed(user.id, fed_name, fed_id)
        if not x:
            await message.reply_text(
                f"Could not create the federation. Contact @{SUPPORT_CHAT} if the problem persists.",
            )
            return

        await message.reply_text(
            "*You have succeeded in creating a new federation!*"
            "\nName: `{}`"
            "\nID: `{}`"
            "\n\nUse the command below to join the federation:"
            "\n`/joinfed {}`".format(fed_name, fed_id, fed_id),
            parse_mode=ParseMode.MARKDOWN,
        )
        if EVENT_LOGS:
            try:
                await _notify(
                    client,
                    EVENT_LOGS,
                    "New Federation: <b>{}</b>\nID: <pre>{}</pre>".format(
                        fed_name, fed_id
                    ),
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                LOGGER.warning("Cannot send a message to EVENT_LOGS", exc_info=True)
    else:
        await message.reply_text(
            "Please write down the name of the federation",
        )


@on_message(filters.command("delfed"), chained=True)
async def del_fed(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user
    if chat.type != ChatType.PRIVATE:
        await message.reply_text(
            "Federations can only be deleted by privately messaging me.",
        )
        return
    if args:
        is_fed_id = args[0]
        getinfo = sql.get_fed_info(is_fed_id)
        if getinfo is False:
            await message.reply_text("This federation does not exist.")
            return
        if int(getinfo["owner"]) == int(user.id) or int(user.id) == OWNER_ID:
            fed_id = is_fed_id
        else:
            await message.reply_text("Only federation owners can do this!")
            return
    else:
        owned = sql.get_user_owner_fed_full(user.id)
        if not owned:
            await message.reply_text("You do not own a federation.")
            return
        fed_id = owned[0]["fed_id"]
        getinfo = sql.get_fed_info(fed_id)
        if getinfo is False:
            await message.reply_text("This federation does not exist.")
            return

    if is_user_fed_owner(fed_id, user.id) is False:
        await message.reply_text("Only federation owners can do this!")
        return

    await message.reply_text(
        "You sure you want to delete your federation? This cannot be reverted, you will lose your entire ban list, and '{}' will be permanently lost.".format(
            getinfo["fname"],
        ),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="⚠️ Delete Federation ⚠️",
                        callback_data="rmfed_{}:{}".format(fed_id, user.id),
                        style=ButtonStyle.DANGER,
                    ),
                ],
                [
                    InlineKeyboardButton(
                        text="Cancel",
                        callback_data="rmfed_cancel",
                        style=ButtonStyle.DANGER,
                    )
                ],
            ],
        ),
    )


@on_message(filters.command("renamefed"), chained=True)
async def rename_fed(client, message: Message):
    user = message.from_user
    msg = message
    raw = msg.text.split(None, 1)
    if len(raw) < 2 or not raw[1].strip():
        return await msg.reply_text("Usage: /renamefed <newname>")

    rest = raw[1].strip()
    parts = rest.split(None, 1)

    # Support both /renamefed <fed_id> <newname> and /renamefed <newname>.
    if len(parts) == 2 and sql.get_fed_info(parts[0]):
        fed_id, newname = parts[0], parts[1].strip()
    else:
        owned = sql.get_user_owner_fed_full(user.id)
        if not owned:
            return await msg.reply_text("You do not own a federation.")
        fed_id = owned[0]["fed_id"]
        newname = rest

    verify_fed = sql.get_fed_info(fed_id)
    if not verify_fed:
        return await msg.reply_text("That federation does not exist.")

    if is_user_fed_owner(fed_id, user.id):
        sql.rename_fed(fed_id, user.id, newname)
        await msg.reply_text(f"Federation renamed to {newname}.")
    else:
        await msg.reply_text("Only federation owner can do this!")


@on_message(filters.command("chatfed"), chained=True)
async def fed_chat(client, message: Message):
    chat = message.chat
    fed_id = sql.get_fed_id(chat.id)

    user_id = message.from_user.id
    if not await is_user_admin(message.chat, user_id):
        await message.reply_text(
            "You must be an admin to run this command.",
        )
        return

    if not fed_id:
        await message.reply_text("This group is not in any federation!")
        return

    chat = message.chat
    info = sql.get_fed_info(fed_id)

    text = "This group is part of the following federation:"
    text += "\n{} (ID: <code>{}</code>)".format(info["fname"], fed_id)

    await message.reply_text(text, parse_mode=ParseMode.HTML)


@on_message(filters.command("joinfed"), chained=True)
async def join_fed(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user

    if chat.type == ChatType.PRIVATE:
        await send_message(
            message,
            "This command works only in groups, not in PM.",
        )
        return

    fed_id = sql.get_fed_id(chat.id)
    quiet = await asyncio.to_thread(
        toggle_sql.is_toggle_on, chat.id, toggle_sql.QUIET_FED
    )

    if user.id not in SUDO_USERS:
        try:
            member = await client.get_chat_member(chat.id, user.id)
            is_owner = member.status == ChatMemberStatus.OWNER
        except RPCError:
            is_owner = False
        if not is_owner:
            await message.reply_text(
                "Only group creators can use this command!",
            )
            return
    if fed_id:
        await message.reply_text("A chat can join only one federation.")
        return

    if len(args) >= 1:
        getfed = sql.search_fed_by_id(args[0])
        if getfed is False:
            await message.reply_text("Please enter a valid federation ID")
            return

        x = sql.chat_join_fed(args[0], chat.title, chat.id)
        if not x:
            await message.reply_text(
                f"Could not join the federation. Contact @{SUPPORT_CHAT} if the problem persists.",
            )
            return

        get_fedlog = await sql.get_fed_log(args[0])
        if get_fedlog:
            if ast.literal_eval(get_fedlog):
                await _notify(
                    client,
                    get_fedlog,
                    "Chat *{}* has joined the federation *{}*".format(
                        chat.title,
                        getfed["fname"],
                    ),
                    parse_mode=ParseMode.MARKDOWN,
                    message_thread_id=(
                        message.message_thread_id if chat.is_forum else None
                    ),
                )

        if not quiet:
            await message.reply_text(
                "This group has joined the federation: {}!".format(getfed["fname"]),
            )
    else:
        await message.reply_text("Please enter a federation ID.")


@on_message(filters.command("leavefed"), chained=True)
async def leave_fed(client, message: Message):
    chat = message.chat
    user = message.from_user

    if chat.type == ChatType.PRIVATE:
        await send_message(
            message,
            "This command works only in groups, not in PM.",
        )
        return

    fed_id = sql.get_fed_id(chat.id)
    fed_info = sql.get_fed_info(fed_id)
    quiet = await asyncio.to_thread(
        toggle_sql.is_toggle_on, chat.id, toggle_sql.QUIET_FED
    )

    try:
        member = await client.get_chat_member(chat.id, user.id)
        getuser = member.status
    except RPCError:
        getuser = None
    if getuser == ChatMemberStatus.OWNER or user.id in SUDO_USERS:
        if sql.chat_leave_fed(chat.id) is True:
            get_fedlog = await sql.get_fed_log(fed_id)
            if get_fedlog:
                if ast.literal_eval(get_fedlog):
                    await _notify(
                        client,
                        get_fedlog,
                        "Chat *{}* has left the federation *{}*".format(
                            chat.title,
                            fed_info["fname"],
                        ),
                        parse_mode=ParseMode.MARKDOWN,
                        message_thread_id=(
                            message.message_thread_id if chat.is_forum else None
                        ),
                    )
            if not quiet:
                await send_message(
                    message,
                    "This group has left the federation {}!".format(fed_info["fname"]),
                )
        else:
            await message.reply_text(
                "How can you leave a federation that you never joined?!",
            )
    else:
        await message.reply_text("Only group creators can use this command!")


@on_message(filters.command(["fpromote", "fedpromote"]), chained=True)
async def user_join_fed(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user
    msg = message

    if chat.type == ChatType.PRIVATE:
        await send_message(
            message,
            "This command works only in groups, not in PM.",
        )
        return

    fed_id = sql.get_fed_id(chat.id)

    if is_user_fed_owner(fed_id, user.id) or user.id in SUDO_USERS:
        user_id = await extract_user(msg, args)
        if not user_id:
            user_id = msg.from_user.id
        elif not msg.reply_to_message and (
            not args
            or (
                len(args) >= 1
                and not args[0].startswith("@")
                and not args[0].isdigit()
                and not any(
                    e.type in (MessageEntityType.TEXT_MENTION, "text_mention")
                    for e in (msg.entities or ())
                )
            )
        ):
            await msg.reply_text("I cannot extract user from this message")
            return

        getuser = sql.search_user_in_fed(fed_id, user_id)
        fed_id = sql.get_fed_id(chat.id)
        info = sql.get_fed_info(fed_id)
        get_owner = ast.literal_eval(info["fusers"])["owner"]
        if int(user_id) == int(get_owner):
            await message.reply_text(
                "That user is the federation owner.",
            )
            return
        if getuser:
            await message.reply_text(
                "That user is already a federation admin.",
            )
            return
        if user_id == client.me.id:
            await message.reply_text(
                "I am already a federation admin in every federation.",
            )
            return
        res = sql.user_join_fed(fed_id, user_id)
        if res:
            await message.reply_text("User promoted.")
        else:
            await message.reply_text("Could not promote.")
    else:
        await message.reply_text("Only federation owners can do this!")


@on_message(filters.command(["fdemote", "feddemote"]), chained=True)
async def user_demote_fed(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user

    if chat.type == ChatType.PRIVATE:
        await send_message(
            message,
            "This command works only in groups, not in PM.",
        )
        return

    fed_id = sql.get_fed_id(chat.id)

    if is_user_fed_owner(fed_id, user.id):
        msg = message
        user_id = await extract_user(msg, args)
        if not user_id:
            user_id = msg.from_user.id
        elif not msg.reply_to_message and (
            not args
            or (
                len(args) >= 1
                and not args[0].startswith("@")
                and not args[0].isdigit()
                and not any(
                    e.type in (MessageEntityType.TEXT_MENTION, "text_mention")
                    for e in (msg.entities or ())
                )
            )
        ):
            await msg.reply_text("I cannot extract user from this message")
            return

        if user_id == client.me.id:
            await message.reply_text(
                "I cannot demote myself.",
            )
            return

        if sql.search_user_in_fed(fed_id, user_id) is False:
            await message.reply_text(
                "I cannot demote people who are not federation admins!",
            )
            return

        res = sql.user_demote_fed(fed_id, user_id)
        if res is True:
            await message.reply_text("User demoted.")
        else:
            await message.reply_text("Could not demote.")
    else:
        await message.reply_text("Only federation owners can do this!")
        return


@on_message(filters.command("feddemoteme"), chained=True)
async def fed_demote_me(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    user = message.from_user

    if not args:
        await message.reply_text("Usage: /feddemoteme <fedID>")
        return

    fed_id = args[0]
    info = sql.get_fed_info(fed_id)
    if not info:
        await message.reply_text("This federation does not exist.")
        return
    if is_user_fed_owner(fed_id, user.id):
        await message.reply_text("The federation owner cannot be demoted.")
        return
    if not is_user_fed_admin(fed_id, user.id) or not sql.search_user_in_fed(
        fed_id, user.id
    ):
        await message.reply_text("You are not a federation admin in that federation.")
        return

    if sql.user_demote_fed(fed_id, user.id):
        await message.reply_text("You have been demoted from the federation.")
    else:
        await message.reply_text("Could not demote.")


@on_message(filters.command("fedreason"), chained=True)
async def fed_reason(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user

    if chat.type == ChatType.PRIVATE:
        if len(args) < 2:
            await message.reply_text("Usage: /fedreason <on|off> <fedID> in PM.")
            return
        setting, fed_id = args[0].lower(), args[1]
    else:
        fed_id = sql.get_fed_id(chat.id)
        if not fed_id:
            await message.reply_text("This group is not in any federation!")
            return
        if not args:
            await message.reply_text("Usage: /fedreason <on|off>")
            return
        setting = args[0].lower()

    info = sql.get_fed_info(fed_id)
    if not info:
        await message.reply_text("This federation does not exist.")
        return
    if not is_user_fed_owner(fed_id, user.id):
        await message.reply_text("Only federation owners can do this!")
        return

    if setting in ("on", "yes"):
        sql.set_fed_reason(fed_id, True)
        await message.reply_text("Fed bans now require a reason.")
    elif setting in ("off", "no"):
        sql.set_fed_reason(fed_id, False)
        await message.reply_text("Fed bans no longer require a reason.")
    else:
        await message.reply_text("Enter on or off.")


@on_message(filters.group & filters.command("quietfed"), chained=True)
@check_admin(is_user=True)
async def quiet_fed(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat

    if args:
        arg = args[0].lower()
        if arg in ("on", "yes"):
            enabled = True
        elif arg in ("off", "no"):
            enabled = False
        else:
            await message.reply_text("Enter on or off.")
            return
        await asyncio.to_thread(
            toggle_sql.set_toggle, chat.id, toggle_sql.QUIET_FED, enabled
        )
        state = "hidden" if enabled else "shown"
        await message.reply_text(
            f"Federation join and leave notices are now {state} in this chat."
        )
    else:
        current = await asyncio.to_thread(
            toggle_sql.is_toggle_on, chat.id, toggle_sql.QUIET_FED
        )
        state = "hidden" if current else "shown"
        await message.reply_text(
            f"Federation join and leave notices are currently {state} in this chat."
        )


@on_message(filters.command("fedinfo"), chained=True)
async def fed_info(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user
    if args:
        fed_id = args[0]
        info = sql.get_fed_info(fed_id)
        if not info:
            await send_message(message, "This federation does not exist.")
            return
    else:
        if chat.type == ChatType.PRIVATE:
            owned = sql.get_user_owner_fed_full(user.id)
            if not owned:
                await send_message(
                    message,
                    "You need to provide a fedid to check fedinfo in PM.",
                )
                return
            fed_id = owned[0]["fed_id"]
            info = sql.get_fed_info(fed_id)
        else:
            fed_id = sql.get_fed_id(chat.id)
            if not fed_id:
                await send_message(
                    message,
                    "This group is not in any federation!",
                )
                return
            info = sql.get_fed_info(fed_id)

    if not info:
        await send_message(message, "This federation does not exist.")
        return

    if is_user_fed_admin(fed_id, user.id) is False:
        await message.reply_text("Only a federation admin can do this!")
        return

    owner = await client.get_chat(info["owner"])
    try:
        owner_name = owner.first_name + " " + owner.last_name
    except AttributeError, TypeError:
        owner_name = owner.first_name
    FEDADMIN = sql.all_fed_users(fed_id)
    TotalAdminFed = len(FEDADMIN)

    text = "<b>Federation Information:</b>"
    text += "\nFedID: <code>{}</code>".format(fed_id)
    text += "\nName: {}".format(info["fname"])
    text += "\nCreator: {}".format(mention_html(owner.id, owner_name))
    text += "\nAll Admins: <code>{}</code>".format(TotalAdminFed)
    getfban = sql.get_all_fban_users(fed_id)
    text += "\nTotal banned users: <code>{}</code>".format(len(getfban))
    getfchat = sql.all_fed_chats(fed_id)
    text += "\nNumber of groups in this federation: <code>{}</code>".format(
        len(getfchat),
    )

    await message.reply_text(text, parse_mode=ParseMode.HTML)


@on_message(filters.command("fedadmins"), chained=True)
async def fed_admin(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user

    if args:
        fed_id = args[0]
        info = sql.get_fed_info(fed_id)
        if not info:
            await message.reply_text("This federation does not exist.")
            return
    else:
        if chat.type == ChatType.PRIVATE:
            await send_message(
                message,
                "This command works only in groups, not in PM.",
            )
            return
        fed_id = sql.get_fed_id(chat.id)
        if not fed_id:
            await message.reply_text("This group is not in any federation!")
            return
        info = sql.get_fed_info(fed_id)

    if not info:
        await message.reply_text("This federation does not exist.")
        return

    if is_user_fed_admin(fed_id, user.id) is False:
        await message.reply_text("Only federation admins can do this!")
        return

    text = "<b>Federation Admin {}:</b>\n\n".format(info["fname"])
    text += "Owner:\n"
    owner = await client.get_chat(info["owner"])
    try:
        owner_name = owner.first_name + " " + owner.last_name
    except AttributeError, TypeError:
        owner_name = owner.first_name
    text += " • {}\n".format(mention_html(owner.id, owner_name))

    members = sql.all_fed_members(fed_id)
    if len(members) == 0:
        text += "\n🔱 There are no admins in this federation"
    else:
        text += "\n🔱 Admin:\n"
        for x in members:
            member = await client.get_chat(x)
            text += " • {}\n".format(mention_html(member.id, member.first_name))

    await message.reply_text(text, parse_mode=ParseMode.HTML)


@on_message(*disableable("fban"), chained=True)
async def fed_ban(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user

    if chat.type == ChatType.PRIVATE:
        owned = sql.get_user_owner_fed_full(user.id)
        if not owned:
            await send_message(
                message,
                "You do not own a federation. Federation bans from PM apply to the federation you own.",
            )
            return
        fed_id = owned[0]["fed_id"]
    else:
        fed_id = sql.get_fed_id(chat.id)
        if not fed_id:
            await message.reply_text(
                "This group is not a part of any federation!",
            )
            return

    info = sql.get_fed_info(fed_id)
    getfednotif = sql.user_feds_report(info["owner"])

    if is_user_fed_admin(fed_id, user.id) is False:
        await message.reply_text("Only federation admins can do this!")
        return

    user_id, reason = await extract_unt_fedban(message, args)

    if not user_id:
        await message.reply_text("You don't seem to be referring to a user")
        return

    if not reason and sql.get_fed_reason(fed_id):
        await message.reply_text("A reason is required for fedbans in this federation.")
        return

    fban, fbanreason, fbantime = sql.get_fban_user(fed_id, user_id)

    if user_id == client.me.id:
        await message.reply_text(
            "I cannot kick the group creator.",
        )
        return

    if is_user_fed_owner(fed_id, user_id) is True:
        await message.reply_text("That user cannot be fed-banned.")
        return

    if is_user_fed_admin(fed_id, user_id) is True:
        await message.reply_text("Federation admins cannot be fed-banned.")
        return

    if user_id == OWNER_ID:
        await message.reply_text("Users at the God level cannot be fed-banned.")
        return

    if int(user_id) in SUDO_USERS:
        await message.reply_text("Sudo users cannot be fed-banned.")
        return

    if user_id in (ChatID.SERVICE_CHAT, ChatID.ANONYMOUS_ADMIN):
        await message.reply_text("I cannot act on that user.")
        return

    fban_user_id = int(user_id)
    user_info = get_user_info(fban_user_id) or {}
    fban_user_name = user_info.get("name") or f"user({fban_user_id})"
    fban_user_lname = None
    fban_user_uname = user_info.get("username") or None
    user_target = mention_html(fban_user_id, fban_user_name)

    if fban:
        fed_name = info["fname"]
        temp = sql.un_fban_user(fed_id, fban_user_id)
        if not temp:
            await message.reply_text("Failed to update the reason for fedban!")
            return
        x = sql.fban_user(
            fed_id,
            fban_user_id,
            fban_user_name,
            fban_user_lname,
            fban_user_uname,
            reason,
            int(time.time()),
        )
        if not x:
            await message.reply_text(
                f"Failed to ban from the federation! If this problem continues, contact @{SUPPORT_CHAT}.",
            )
            return

        fed_chats = sql.all_fed_chats(fed_id)
        await _notify(
            client,
            chat.id,
            _fed_notice(
                "FedBan reason updated",
                fed_name,
                mention_html(user.id, user.first_name),
                user_target,
                fban_user_id,
                reason,
            ),
            parse_mode="HTML",
        )
        if getfednotif:
            await _notify(
                client,
                info["owner"],
                _fed_notice(
                    "FedBan reason updated",
                    fed_name,
                    mention_html(user.id, user.first_name),
                    user_target,
                    fban_user_id,
                    reason,
                ),
                parse_mode="HTML",
            )
        # Skip the log channel itself so the action is not echoed there
        get_fedlog = await sql.get_fed_log(fed_id)
        if get_fedlog:
            if int(get_fedlog) != int(chat.id):
                await _notify(
                    client,
                    get_fedlog,
                    _fed_notice(
                        "FedBan reason updated",
                        fed_name,
                        mention_html(user.id, user.first_name),
                        user_target,
                        fban_user_id,
                        reason,
                    ),
                    parse_mode="HTML",
                )
        for fedschat in fed_chats:
            try:
                # Do not spam all fed chats
                await client.ban_chat_member(fedschat, fban_user_id)
            except RPCError as excp:
                if _matches_fed_error(excp, FBAN_ERRORS):
                    try:
                        await client.get_chat(fedschat)
                    except RPCError:
                        sql.chat_leave_fed(fedschat)
                        LOGGER.info(
                            "Chat {} has leave fed {} because I was kicked".format(
                                fedschat,
                                info["fname"],
                            ),
                        )
                        continue
                elif _is_user_id_invalid(excp):
                    break
                else:
                    LOGGER.warning(
                        "Could not fban on {} because: {}".format(fedschat, excp),
                    )
        # Also do not spam all fed admins

        # Fban for fed subscriber
        subscriber = list(sql.get_subscriber(fed_id))
        if len(subscriber) != 0:
            for fedsid in subscriber:
                all_fedschat = sql.all_fed_chats(fedsid)
                for fedschat in all_fedschat:
                    try:
                        await client.ban_chat_member(fedschat, fban_user_id)
                    except RPCError as excp:
                        if _matches_fed_error(excp, FBAN_ERRORS):
                            try:
                                await client.get_chat(fedschat)
                            except RPCError:
                                targetfed_id = sql.get_fed_id(fedschat)
                                sql.unsubs_fed(fed_id, targetfed_id)
                                LOGGER.info(
                                    "Chat {} has unsub fed {} because I was kicked".format(
                                        fedschat,
                                        info["fname"],
                                    ),
                                )
                                continue
                        elif _is_user_id_invalid(excp):
                            break
                        else:
                            LOGGER.warning(
                                "Unable to fban on {} because: {}".format(
                                    fedschat,
                                    excp,
                                ),
                            )
        return

    fed_name = info["fname"]

    x = sql.fban_user(
        fed_id,
        fban_user_id,
        fban_user_name,
        fban_user_lname,
        fban_user_uname,
        reason,
        int(time.time()),
    )
    if not x:
        await message.reply_text(
            f"Failed to ban from the federation! If this problem continues, contact @{SUPPORT_CHAT}.",
        )
        return

    fed_chats = sql.all_fed_chats(fed_id)
    await _notify(
        client,
        chat.id,
        _fed_notice(
            "New FedBan",
            fed_name,
            mention_html(user.id, user.first_name),
            user_target,
            fban_user_id,
            reason,
        ),
        parse_mode="HTML",
    )
    if getfednotif:
        await _notify(
            client,
            info["owner"],
            _fed_notice(
                "New FedBan",
                fed_name,
                mention_html(user.id, user.first_name),
                user_target,
                fban_user_id,
                reason,
            ),
            parse_mode="HTML",
        )
    # Skip the log channel itself so the action is not echoed there
    get_fedlog = await sql.get_fed_log(fed_id)
    if get_fedlog:
        if int(get_fedlog) != int(chat.id):
            await _notify(
                client,
                get_fedlog,
                _fed_notice(
                    "New FedBan",
                    fed_name,
                    mention_html(user.id, user.first_name),
                    user_target,
                    fban_user_id,
                    reason,
                ),
                parse_mode="HTML",
            )
    for fedschat in fed_chats:
        try:
            # Do not spam all fed chats
            await client.ban_chat_member(fedschat, fban_user_id)
        except RPCError as excp:
            if _matches_fed_error(excp, FBAN_ERRORS):
                pass
            elif _is_user_id_invalid(excp):
                break
            else:
                LOGGER.warning(
                    "Could not fban on {} because: {}".format(fedschat, excp),
                )

        # Also do not spam all fed admins

    # Fban for fed subscriber
    subscriber = list(sql.get_subscriber(fed_id))
    if len(subscriber) != 0:
        for fedsid in subscriber:
            all_fedschat = sql.all_fed_chats(fedsid)
            for fedschat in all_fedschat:
                try:
                    await client.ban_chat_member(fedschat, fban_user_id)
                except RPCError as excp:
                    if _matches_fed_error(excp, FBAN_ERRORS):
                        try:
                            await client.get_chat(fedschat)
                        except RPCError:
                            targetfed_id = sql.get_fed_id(fedschat)
                            sql.unsubs_fed(fed_id, targetfed_id)
                            LOGGER.info(
                                "Chat {} has unsub fed {} because I was kicked".format(
                                    fedschat,
                                    info["fname"],
                                ),
                            )
                            continue
                    elif _is_user_id_invalid(excp):
                        break
                    else:
                        LOGGER.warning(
                            "Unable to fban on {} because: {}".format(
                                fedschat,
                                excp,
                            ),
                        )


@on_message(filters.command("unfban"), chained=True)
async def unfban(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user

    if chat.type == ChatType.PRIVATE:
        owned = sql.get_user_owner_fed_full(user.id)
        if not owned:
            await send_message(
                message,
                "You do not own a federation. Federation unbans from PM apply to the federation you own.",
            )
            return
        fed_id = owned[0]["fed_id"]
    else:
        fed_id = sql.get_fed_id(chat.id)
        if not fed_id:
            await message.reply_text(
                "This group is not a part of any federation!",
            )
            return

    info = sql.get_fed_info(fed_id)
    getfednotif = sql.user_feds_report(info["owner"])

    if is_user_fed_admin(fed_id, user.id) is False:
        await message.reply_text("Only federation admins can do this!")
        return

    user_id = await extract_user_fban(message, args)
    if not user_id:
        await message.reply_text("You do not seem to be referring to a user.")
        return

    fban_user_id = int(user_id)
    user_info = get_user_info(fban_user_id) or {}
    fban_user_name = user_info.get("name") or f"user({fban_user_id})"
    user_target = mention_html(fban_user_id, fban_user_name)

    fban, fbanreason, fbantime = sql.get_fban_user(fed_id, fban_user_id)
    if fban is False:
        await message.reply_text("This user is not fbanned!")
        return

    chat_list = sql.all_fed_chats(fed_id)
    await _notify(
        client,
        chat.id,
        _fed_notice(
            "Un-FedBan",
            info["fname"],
            mention_html(user.id, user.first_name),
            user_target,
            fban_user_id,
        ),
        parse_mode="HTML",
    )
    if getfednotif:
        await _notify(
            client,
            info["owner"],
            _fed_notice(
                "Un-FedBan",
                info["fname"],
                mention_html(user.id, user.first_name),
                user_target,
                fban_user_id,
            ),
            parse_mode="HTML",
        )
    # Skip the log channel itself so the action is not echoed there
    get_fedlog = await sql.get_fed_log(fed_id)
    if get_fedlog:
        if int(get_fedlog) != int(chat.id):
            await _notify(
                client,
                get_fedlog,
                _fed_notice(
                    "Un-FedBan",
                    info["fname"],
                    mention_html(user.id, user.first_name),
                    user_target,
                    fban_user_id,
                ),
                parse_mode="HTML",
            )
    # Remove the ban record first. If the chat unbans fail, the user is no
    # longer treated as federation-banned on their next join.
    try:
        x = sql.un_fban_user(fed_id, user_id)
        if not x:
            await send_message(
                message,
                "Could not remove the federation ban. The ban may already be removed.",
            )
            return
    except SQLAlchemyError:
        LOGGER.exception("Unable to un-fedban %s from fed %s", user_id, fed_id)
        return

    unfbanned_in_chats = 0
    for fedchats in chat_list:
        unfbanned_in_chats += 1
        try:
            member = await client.get_chat_member(fedchats, user_id)
            if member.status == ChatMemberStatus.BANNED:
                await client.unban_chat_member(fedchats, user_id)
            # Do not spam all fed chats
        except RPCError as excp:
            if _matches_fed_error(excp, UNFBAN_ERRORS):
                pass
            elif _is_user_id_invalid(excp):
                break
            else:
                LOGGER.warning(
                    "Could not unfban on {} because: {}".format(fedchats, excp),
                )

    # UnFban for fed subscriber
    subscriber = list(sql.get_subscriber(fed_id))
    if len(subscriber) != 0:
        for fedsid in subscriber:
            all_fedschat = sql.all_fed_chats(fedsid)
            for fedschat in all_fedschat:
                try:
                    await client.unban_chat_member(fedschat, user_id)
                except RPCError as excp:
                    if _matches_fed_error(excp, UNFBAN_ERRORS):
                        try:
                            await client.get_chat(fedschat)
                        except RPCError:
                            targetfed_id = sql.get_fed_id(fedschat)
                            sql.unsubs_fed(fed_id, targetfed_id)
                            LOGGER.info(
                                "Chat {} has unsub fed {} because I was kicked".format(
                                    fedschat,
                                    info["fname"],
                                ),
                            )
                            continue
                    elif _is_user_id_invalid(excp):
                        break
                    else:
                        LOGGER.warning(
                            "Unable to unfban on {} because: {}".format(
                                fedschat,
                                excp,
                            ),
                        )

    if unfbanned_in_chats == 0:
        await send_message(
            message,
            "This person has been un-fbanned in 0 chats.",
        )
    if unfbanned_in_chats > 0:
        await send_message(
            message,
            "This person has been un-fbanned in {} chats.".format(unfbanned_in_chats),
        )
    # Also do not spam all fed admins


@on_message(filters.command("setfrules"), chained=True)
async def set_frules(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user

    if chat.type == ChatType.PRIVATE:
        await send_message(
            message,
            "This command works only in groups, not in PM.",
        )
        return

    fed_id = sql.get_fed_id(chat.id)

    if not fed_id:
        await message.reply_text("This group is not in any federation!")
        return

    if is_user_fed_admin(fed_id, user.id) is False:
        await message.reply_text("Only fed admins can do this!")
        return

    if len(args) >= 1:
        msg = message
        raw_text = msg.text
        args = raw_text.split(None, 1)  # use python's maxsplit to separate cmd and args
        if len(args) == 2:
            txt = args[1]
            offset = len(txt) - len(raw_text)  # set correct offset relative to command
            markdown_rules = markdown_parser(txt, offset=offset)
        x = sql.set_frules(fed_id, markdown_rules)
        if not x:
            await message.reply_text(
                f"Could not set federation rules. Contact @{SUPPORT_CHAT} if the problem persists.",
            )
            return

        rules = sql.get_fed_info(fed_id)["frules"]
        getfed = sql.get_fed_info(fed_id)
        get_fedlog = await sql.get_fed_log(fed_id)
        if get_fedlog:
            if ast.literal_eval(get_fedlog):
                await _notify(
                    client,
                    get_fedlog,
                    "*{}* has updated federation rules for fed *{}*".format(
                        user.first_name,
                        getfed["fname"],
                    ),
                    parse_mode=ParseMode.MARKDOWN,
                    message_thread_id=(
                        message.message_thread_id if chat.is_forum else None
                    ),
                )
        await message.reply_text(f"Federation rules updated:\n{rules}!")
    else:
        await message.reply_text("Please write rules to set this up!")


@on_message(filters.command("frules"), chained=True)
async def get_frules(client, message: Message):
    chat = message.chat

    if chat.type == ChatType.PRIVATE:
        await send_message(
            message,
            "This command works only in groups, not in PM.",
        )
        return

    fed_id = sql.get_fed_id(chat.id)
    if not fed_id:
        await message.reply_text("This group is not in any federation!")
        return

    rules = sql.get_frules(fed_id)
    text = "*Rules in this fed:*\n"
    text += rules
    await message.reply_text(text, parse_mode=ParseMode.MARKDOWN)


@on_message(filters.command("clearfrules"), chained=True)
async def clear_frules(client, message: Message):
    chat = message.chat
    user = message.from_user

    if chat.type == ChatType.PRIVATE:
        await message.reply_text("This command works only in groups, not in PM.")
        return

    fed_id = sql.get_fed_id(chat.id)
    if not fed_id:
        await message.reply_text("This group is not in any federation!")
        return
    if not is_user_fed_admin(fed_id, user.id):
        await message.reply_text("Only fed admins can do this!")
        return

    sql.set_frules(fed_id, "Rules is not set in this federation.")
    await message.reply_text("Federation rules cleared.")


@on_message(filters.command("fbroadcast"), chained=True)
async def fed_broadcast(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    msg = message
    user = message.from_user
    chat = message.chat

    if chat.type == ChatType.PRIVATE:
        await send_message(
            message,
            "This command works only in groups, not in PM.",
        )
        return

    if args:
        chat = message.chat
        fed_id = sql.get_fed_id(chat.id)
        fedinfo = sql.get_fed_info(fed_id)
        if is_user_fed_owner(fed_id, user.id) is False:
            await message.reply_text("Only federation owners can do this!")
            return
        raw_text = msg.text
        args = raw_text.split(None, 1)  # use python's maxsplit to separate cmd and args
        txt = args[1]
        offset = len(txt) - len(raw_text)  # set correct offset relative to command
        text_parser = markdown_parser(txt, offset=offset)
        text = text_parser
        broadcaster = user.first_name or user.last_name or str(user.id)
        text += "\n\n- {}".format(mention_markdown(user.id, broadcaster))
        chat_list = sql.all_fed_chats(fed_id)
        failed = 0
        for chat in chat_list:
            title = "*New broadcast from Fed {}*\n".format(fedinfo["fname"])
            try:
                await _notify(
                    client,
                    chat,
                    title + text,
                    parse_mode=ParseMode.MARKDOWN,
                )
            except RPCError:
                try:
                    await client.get_chat(chat)
                except RPCError:
                    failed += 1
                    sql.chat_leave_fed(chat)
                    LOGGER.info(
                        "Chat {} has left fed {} because I was kicked".format(
                            chat,
                            fedinfo["fname"],
                        ),
                    )
                    continue
                failed += 1
                LOGGER.warning("Couldn't send broadcast to {}".format(str(chat)))

        send_text = "The federation broadcast is complete"
        if failed >= 1:
            send_text += "{} the group failed to receive the message, probably because it left the Federation.".format(
                failed,
            )
        await message.reply_text(send_text)


@on_message(filters.command("fbanlist"), chained=True)
async def fed_ban_list(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user

    if chat.type == ChatType.PRIVATE:
        await send_message(
            message,
            "This command works only in groups, not in PM.",
        )
        return

    fed_id = sql.get_fed_id(chat.id)
    info = sql.get_fed_info(fed_id)

    if not fed_id:
        await message.reply_text(
            "This group is not a part of any federation!",
        )
        return

    if is_user_fed_owner(fed_id, user.id) is False:
        await message.reply_text("Only Federation owners can do this!")
        return

    user = message.from_user
    chat = message.chat
    getfban = sql.get_all_fban_users(fed_id)
    if len(getfban) == 0:
        await message.reply_text(
            "The federation ban list of {} is empty".format(info["fname"]),
            parse_mode=ParseMode.HTML,
        )
        return

    if args:
        if args[0] == "json":
            jam = time.time()
            new_jam = jam + 1800
            cek = get_chat(chat.id, chat_data)
            if cek.get("status"):
                if jam <= int(cek.get("value")):
                    waktu = time.strftime(
                        "%H:%M:%S %d/%m/%Y",
                        time.localtime(cek.get("value")),
                    )
                    await message.reply_text(
                        "You can backup your data once every 30 minutes!\nYou can back up data again at `{}`".format(
                            waktu,
                        ),
                        parse_mode=ParseMode.MARKDOWN,
                    )
                    return
                else:
                    if user.id not in SUDO_USERS:
                        put_chat(chat.id, new_jam, chat_data)
            else:
                if user.id not in SUDO_USERS:
                    put_chat(chat.id, new_jam, chat_data)
            backups = ""
            for users in getfban:
                getuserinfo = sql.get_all_fban_users_target(fed_id, users)
                json_parser = {
                    "user_id": users,
                    "first_name": getuserinfo["first_name"],
                    "last_name": getuserinfo["last_name"],
                    "user_name": getuserinfo["user_name"],
                    "reason": getuserinfo["reason"],
                }
                backups += json.dumps(json_parser)
                backups += "\n"
            with BytesIO(str.encode(backups)) as output:
                output.name = "mikobot_fbanned_users.json"
                await message.reply_document(
                    document=output,
                    file_name="mikobot_fbanned_users.json",
                    caption="Total {} User are blocked by the Federation {}.".format(
                        len(getfban),
                        info["fname"],
                    ),
                )
            return
        elif args[0] in ("csv", "minicsv"):
            mini = args[0] == "minicsv"
            jam = time.time()
            new_jam = jam + 1800
            cek = get_chat(chat.id, chat_data)
            if cek.get("status"):
                if jam <= int(cek.get("value")):
                    waktu = time.strftime(
                        "%H:%M:%S %d/%m/%Y",
                        time.localtime(cek.get("value")),
                    )
                    await message.reply_text(
                        "You can back up data once every 30 minutes!\nYou can back up data again at `{}`".format(
                            waktu,
                        ),
                        parse_mode=ParseMode.MARKDOWN,
                    )
                    return
                else:
                    if user.id not in SUDO_USERS:
                        put_chat(chat.id, new_jam, chat_data)
            else:
                if user.id not in SUDO_USERS:
                    put_chat(chat.id, new_jam, chat_data)
            backups = (
                "id,reason\n" if mini else "id,firstname,lastname,username,reason\n"
            )
            for users in getfban:
                getuserinfo = sql.get_all_fban_users_target(fed_id, users)
                if mini:
                    backups += f"{users},{getuserinfo['reason']}\n"
                else:
                    backups += "{user_id},{first_name},{last_name},{user_name},{reason}".format(
                        user_id=users,
                        first_name=getuserinfo["first_name"],
                        last_name=getuserinfo["last_name"],
                        user_name=getuserinfo["user_name"],
                        reason=getuserinfo["reason"],
                    )
                    backups += "\n"
            file_name = (
                "mikobot_fbanned_users_mini.csv"
                if mini
                else "mikobot_fbanned_users.csv"
            )
            with BytesIO(str.encode(backups)) as output:
                output.name = file_name
                await message.reply_document(
                    document=output,
                    file_name=file_name,
                    caption="Total {} User are blocked by Federation {}.".format(
                        len(getfban),
                        info["fname"],
                    ),
                )
            return

    text = "<b>{} users have been banned from the federation {}:</b>\n".format(
        len(getfban),
        info["fname"],
    )
    for users in getfban:
        getuserinfo = sql.get_all_fban_users_target(fed_id, users)
        if getuserinfo is False:
            text = "There are no users banned from the federation {}".format(
                info["fname"],
            )
            break
        user_name = getuserinfo["first_name"]
        if getuserinfo["last_name"]:
            user_name += " " + getuserinfo["last_name"]
        text += " • {} (<code>{}</code>)\n".format(
            mention_html(users, user_name),
            users,
        )

    try:
        await message.reply_text(text, parse_mode=ParseMode.HTML)
    except RPCError:
        # Too long for one message, so it ships as a document instead.
        jam = time.time()
        new_jam = jam + 1800
        cek = get_chat(chat.id, chat_data)
        if cek.get("status"):
            if jam <= int(cek.get("value")):
                waktu = time.strftime(
                    "%H:%M:%S %d/%m/%Y",
                    time.localtime(cek.get("value")),
                )
                await message.reply_text(
                    "You can back up data once every 30 minutes!\nYou can back up data again at `{}`".format(
                        waktu,
                    ),
                    parse_mode=ParseMode.MARKDOWN,
                )
                return
            else:
                if user.id not in SUDO_USERS:
                    put_chat(chat.id, new_jam, chat_data)
        else:
            if user.id not in SUDO_USERS:
                put_chat(chat.id, new_jam, chat_data)
        cleanr = re.compile("<.*?>")
        cleantext = re.sub(cleanr, "", text)
        with BytesIO(str.encode(cleantext)) as output:
            output.name = "fbanlist.txt"
            await message.reply_document(
                document=output,
                file_name="fbanlist.txt",
                caption="The following is a list of users who are currently fbanned in the Federation {}.".format(
                    info["fname"],
                ),
            )


@on_message(filters.command("fednotif"), chained=True)
async def fed_notif(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user
    msg = message
    fed_id = sql.get_fed_id(chat.id)

    if not fed_id:
        await message.reply_text(
            "This group is not a part of any federation!",
        )
        return

    if args:
        if args[0] in ("yes", "on"):
            sql.set_feds_setting(user.id, True)
            await msg.reply_text(
                "Federation notifications enabled. You will be notified in PM when users are fed-banned or unbanned.",
            )
        elif args[0] in ("no", "off"):
            sql.set_feds_setting(user.id, False)
            await msg.reply_text(
                "Federation notifications disabled.",
            )
        else:
            await msg.reply_text("Enter on or off.", parse_mode=ParseMode.MARKDOWN)
    else:
        getreport = sql.user_feds_report(user.id)
        await msg.reply_text(
            "Your current Federation report preferences: `{}`".format(getreport),
            parse_mode=ParseMode.MARKDOWN,
        )


@on_message(filters.command("fedchats"), chained=True)
async def fed_chats(client, message: Message):
    chat = message.chat
    user = message.from_user

    if chat.type == ChatType.PRIVATE:
        await send_message(
            message,
            "This command works only in groups, not in PM.",
        )
        return

    fed_id = sql.get_fed_id(chat.id)
    info = sql.get_fed_info(fed_id)

    if not fed_id:
        await message.reply_text(
            "This group is not a part of any federation!",
        )
        return

    if is_user_fed_admin(fed_id, user.id) is False:
        await message.reply_text("Only federation admins can do this!")
        return

    getlist = sql.all_fed_chats(fed_id)
    if len(getlist) == 0:
        await message.reply_text(
            "No users are fbanned from the federation {}".format(info["fname"]),
            parse_mode=ParseMode.HTML,
        )
        return

    text = "<b>New chat joined the federation {}:</b>\n".format(info["fname"])
    for chats in getlist:
        try:
            chat_obj = await client.get_chat(chats)
            chat_name = chat_obj.title
        except RPCError:
            sql.chat_leave_fed(chats)
            LOGGER.info(
                "Chat {} has leave fed {} because I was kicked".format(
                    chats,
                    info["fname"],
                ),
            )
            continue
        text += " • {} (<code>{}</code>)\n".format(chat_name, chats)

    try:
        await message.reply_text(text, parse_mode=ParseMode.HTML)
    except RPCError:
        # Same length fallback as the ban list above.
        cleanr = re.compile("<.*?>")
        cleantext = re.sub(cleanr, "", text)
        with BytesIO(str.encode(cleantext)) as output:
            output.name = "fedchats.txt"
            await message.reply_document(
                document=output,
                file_name="fedchats.txt",
                caption="Here is a list of all the chats that joined the federation {}.".format(
                    info["fname"],
                ),
            )


@on_message(filters.command("importfbans"), chained=True)
async def fed_import_bans(client, message: Message):
    chat = message.chat
    user = message.from_user
    msg = message

    if chat.type == ChatType.PRIVATE:
        await send_message(
            message,
            "This command works only in groups, not in PM.",
        )
        return

    fed_id = sql.get_fed_id(chat.id)
    getfed = sql.get_fed_info(fed_id)

    if not fed_id:
        await message.reply_text(
            "This group is not a part of any federation!",
        )
        return

    if is_user_fed_owner(fed_id, user.id) is False:
        await message.reply_text("Only Federation owners can do this!")
        return

    if msg.reply_to_message and msg.reply_to_message.document:
        jam = time.time()
        new_jam = jam + 1800
        cek = get_chat(chat.id, chat_data)
        if cek.get("status"):
            if jam <= int(cek.get("value")):
                waktu = time.strftime(
                    "%H:%M:%S %d/%m/%Y",
                    time.localtime(cek.get("value")),
                )
                await message.reply_text(
                    "You can get your data once every 30 minutes!\nYou can get data again at `{}`".format(
                        waktu,
                    ),
                    parse_mode=ParseMode.MARKDOWN,
                )
                return
            else:
                if user.id not in SUDO_USERS:
                    put_chat(chat.id, new_jam, chat_data)
        else:
            if user.id not in SUDO_USERS:
                put_chat(chat.id, new_jam, chat_data)
        success = 0
        failed = 0
        try:
            downloaded = await client.download_media(
                msg.reply_to_message.document, in_memory=True
            )
            if not downloaded:
                raise RPCError
        except Exception:
            await msg.reply_text(
                "The file could not be read. Try downloading and uploading it again.",
            )
            return
        fileformat = msg.reply_to_message.document.file_name.split(".")[-1]
        import_failed = False
        if fileformat == "json":
            multi_fed_id = []
            multi_import_userid = []
            multi_import_firstname = []
            multi_import_lastname = []
            multi_import_username = []
            multi_import_reason = []
            downloaded.seek(0)
            reading = downloaded.read().decode("UTF-8")
            splitting = reading.split("\n")
            for x in splitting:
                if x == "":
                    continue
                try:
                    data = json.loads(x)
                except json.decoder.JSONDecodeError:
                    failed += 1
                    continue
                try:
                    import_userid = int(data["user_id"])  # Make sure it int
                except KeyError, ValueError, TypeError:
                    failed += 1
                    continue
                import_firstname = str(
                    data.get("first_name") or data.get("firstname") or ""
                )
                import_lastname = str(
                    data.get("last_name") or data.get("lastname") or ""
                )
                import_username = str(
                    data.get("user_name") or data.get("username") or ""
                )
                import_reason = str(data.get("reason") or "")
                if int(import_userid) == client.me.id:
                    failed += 1
                    continue
                if is_user_fed_owner(fed_id, import_userid) is True:
                    failed += 1
                    continue
                if is_user_fed_admin(fed_id, import_userid) is True:
                    failed += 1
                    continue
                if str(import_userid) == str(OWNER_ID):
                    failed += 1
                    continue
                if int(import_userid) in SUDO_USERS:
                    failed += 1
                    continue
                multi_fed_id.append(fed_id)
                multi_import_userid.append(str(import_userid))
                multi_import_firstname.append(import_firstname)
                multi_import_lastname.append(import_lastname)
                multi_import_username.append(import_username)
                multi_import_reason.append(import_reason)
                success += 1
            imported = sql.multi_fban_user(
                multi_fed_id,
                multi_import_userid,
                multi_import_firstname,
                multi_import_lastname,
                multi_import_username,
                multi_import_reason,
            )
            if imported is False:
                import_failed = True
                failed += success
                success = 0
            text = (
                "Block import failed."
                if import_failed
                else "Blocks were successfully imported."
            )
            text += f" {success} people are blocked."
            if failed >= 1:
                text += " {} Failed to import.".format(failed)
            get_fedlog = await sql.get_fed_log(fed_id)
            if get_fedlog:
                if ast.literal_eval(get_fedlog):
                    teks = "Fed *{}* has successfully imported data. {} banned.".format(
                        getfed["fname"],
                        success,
                    )
                    if failed >= 1:
                        teks += " {} Failed to import.".format(failed)
                    await _notify(
                        client,
                        get_fedlog,
                        teks,
                        parse_mode=ParseMode.MARKDOWN,
                        message_thread_id=(
                            message.message_thread_id if chat.is_forum else None
                        ),
                    )
        elif fileformat == "csv":
            multi_fed_id = []
            multi_import_userid = []
            multi_import_firstname = []
            multi_import_lastname = []
            multi_import_username = []
            multi_import_reason = []
            downloaded.seek(0)
            csv_text = downloaded.read().decode("utf8")
            reader = csv.reader(csv_text.splitlines())
            first_row = True
            for data in reader:
                if not data:
                    continue
                if first_row:
                    first_row = False
                    header = [str(col).strip().lower() for col in data]
                    if "id" in header or "user_id" in header:
                        # Header row; use named columns when present.
                        col_index = {name: idx for idx, name in enumerate(header)}

                        def _col(row, *names, _col_index=col_index):
                            for name in names:
                                idx = _col_index.get(name)
                                if idx is not None and idx < len(row):
                                    return str(row[idx])
                            return ""

                        for row in reader:
                            if not row:
                                continue
                            try:
                                import_userid = int(
                                    str(
                                        row[
                                            col_index.get(
                                                "id", col_index.get("user_id", 0)
                                            )
                                        ]
                                    ).strip()
                                )
                            except IndexError, ValueError, TypeError:
                                failed += 1
                                continue
                            import_firstname = _col(row, "firstname", "first_name")
                            import_lastname = _col(row, "lastname", "last_name")
                            import_username = _col(row, "username", "user_name")
                            import_reason = _col(row, "reason")
                            if int(import_userid) == client.me.id:
                                failed += 1
                                continue
                            if is_user_fed_owner(fed_id, import_userid) is True:
                                failed += 1
                                continue
                            if is_user_fed_admin(fed_id, import_userid) is True:
                                failed += 1
                                continue
                            if str(import_userid) == str(OWNER_ID):
                                failed += 1
                                continue
                            if int(import_userid) in SUDO_USERS:
                                failed += 1
                                continue
                            multi_fed_id.append(fed_id)
                            multi_import_userid.append(str(import_userid))
                            multi_import_firstname.append(import_firstname)
                            multi_import_lastname.append(import_lastname)
                            multi_import_username.append(import_username)
                            multi_import_reason.append(import_reason)
                            success += 1
                        break
                    # No header: fall through to positional parsing of this row.
                try:
                    import_userid = int(str(data[0]).strip())  # Make sure it int
                except IndexError, ValueError, TypeError:
                    failed += 1
                    continue
                if len(data) >= 5:
                    import_firstname = str(data[1])
                    import_lastname = str(data[2])
                    import_username = str(data[3])
                    import_reason = str(data[4])
                elif len(data) >= 2:
                    # Minimal format: id,reason
                    import_firstname = ""
                    import_lastname = ""
                    import_username = ""
                    import_reason = str(data[1])
                else:
                    import_firstname = ""
                    import_lastname = ""
                    import_username = ""
                    import_reason = ""
                if int(import_userid) == client.me.id:
                    failed += 1
                    continue
                if is_user_fed_owner(fed_id, import_userid) is True:
                    failed += 1
                    continue
                if is_user_fed_admin(fed_id, import_userid) is True:
                    failed += 1
                    continue
                if str(import_userid) == str(OWNER_ID):
                    failed += 1
                    continue
                if int(import_userid) in SUDO_USERS:
                    failed += 1
                    continue

                multi_fed_id.append(fed_id)
                multi_import_userid.append(str(import_userid))
                multi_import_firstname.append(import_firstname)
                multi_import_lastname.append(import_lastname)
                multi_import_username.append(import_username)
                multi_import_reason.append(import_reason)
                success += 1
            imported = sql.multi_fban_user(
                multi_fed_id,
                multi_import_userid,
                multi_import_firstname,
                multi_import_lastname,
                multi_import_username,
                multi_import_reason,
            )
            if imported is False:
                import_failed = True
                failed += success
                success = 0
            text = (
                "Block import failed."
                if import_failed
                else "Files were imported successfully."
            )
            text += f" {success} people banned."
            if failed >= 1:
                text += " {} Failed to import.".format(failed)
            get_fedlog = await sql.get_fed_log(fed_id)
            if get_fedlog:
                if ast.literal_eval(get_fedlog):
                    teks = "Fed *{}* has successfully imported data. {} banned.".format(
                        getfed["fname"],
                        success,
                    )
                    if failed >= 1:
                        teks += " {} Failed to import.".format(failed)
                    await _notify(
                        client,
                        get_fedlog,
                        teks,
                        parse_mode=ParseMode.MARKDOWN,
                        message_thread_id=(
                            message.message_thread_id if chat.is_forum else None
                        ),
                    )
        else:
            await send_message(message, "This file is not supported.")
            return
        await send_message(message, text)
    else:
        await send_message(
            message,
            "Reply to a .csv or .json federation ban list to import it.",
        )


@on_callback(filters.regex(r"^rmfed_"), chained=True)
async def del_fed_button(client, query: CallbackQuery):
    if query.data == "rmfed_cancel":
        await query.message.edit_text("Federation deletion cancelled")
        await query.answer()
        return

    try:
        fed_id, requested_by = query.data.removeprefix("rmfed_").split(":", 1)
        requested_by = int(requested_by)
    except ValueError:
        await query.answer("This deletion request is invalid.", show_alert=True)
        return

    if (
        query.message.chat.type not in (ChatType.PRIVATE, ChatType.BOT)
        or query.from_user.id != requested_by
    ):
        await query.answer(
            "This deletion request belongs to another user.", show_alert=True
        )
        return

    getfed = sql.get_fed_info(fed_id)
    if not getfed:
        await query.answer("This federation no longer exists.", show_alert=True)
        return
    if not is_user_fed_owner(fed_id, query.from_user.id):
        await query.answer(
            "Only the current federation owner can delete it.", show_alert=True
        )
        return

    if sql.del_fed(fed_id, query.from_user.id):
        await query.answer("Federation deleted.", show_alert=True)
        await query.message.edit_text(
            "You have removed your Federation! Now all the Groups that are connected with `{}` do not have a Federation.".format(
                getfed["fname"],
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
    else:
        await query.answer(
            "Federation deletion failed; no data was removed.", show_alert=True
        )


@on_callback(filters.regex(r"^fedlogset_"), chained=True)
async def fed_log_set_button(client, query: CallbackQuery):
    fed_id = query.data.removeprefix("fedlogset_")
    fedinfo = sql.get_fed_info(fed_id)
    if not fedinfo:
        await query.answer("This federation no longer exists.", show_alert=True)
        return
    if not is_user_fed_owner(fed_id, query.from_user.id):
        await query.answer(
            "Only the federation owner can confirm this.", show_alert=True
        )
        return
    chat = query.message.chat
    setlog = sql.set_fed_log(fed_id, chat.id)
    if setlog:
        await query.answer("Federation log set.", show_alert=True)
        await query.message.edit_text(
            "Federation log `{}` has been set to {}.".format(
                fedinfo["fname"], chat.title or "this channel"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
    else:
        await query.answer("Could not set federation log.", show_alert=True)


@on_callback(filters.regex(r"^fedlogunset_"), chained=True)
async def fed_log_unset_button(client, query: CallbackQuery):
    fed_id = query.data.removeprefix("fedlogunset_")
    fedinfo = sql.get_fed_info(fed_id)
    if not fedinfo:
        await query.answer("This federation no longer exists.", show_alert=True)
        return
    if not is_user_fed_owner(fed_id, query.from_user.id):
        await query.answer(
            "Only the federation owner can confirm this.", show_alert=True
        )
        return
    chat = query.message.chat
    setlog = sql.set_fed_log(fed_id, None)
    if setlog:
        await query.answer("Federation log unset.", show_alert=True)
        await query.message.edit_text(
            "Federation log `{}` has been revoked on {}.".format(
                fedinfo["fname"], chat.title or "this channel"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
    else:
        await query.answer("Could not unset federation log.", show_alert=True)


@on_message(*disableable("fedstat"), chained=True)
async def fed_stat_user(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    msg = message

    if msg.reply_to_message and len(args) == 1:
        replied_user = msg.reply_to_message.from_user
        user_id = replied_user.id if replied_user else None
        fed_id = args[0]
    elif len(args) >= 2:
        user_id = await extract_user(msg, [args[0]])
        if user_id is None and args[0].lstrip("-").isdigit():
            user_id = int(args[0])
        fed_id = args[1]
    elif len(args) == 1:
        # Single arg: user (id/username/mention) for full fedban list.
        user_id = await extract_user(msg, args)
        if user_id is None and args[0].lstrip("-").isdigit():
            user_id = int(args[0])
        fed_id = None
    else:
        user_id = msg.from_user.id if msg.from_user else None
        fed_id = None

    if not user_id:
        await send_message(msg, "I doubt that's a user.")
        return

    if fed_id is not None:
        user_name, reason, banned_at = sql.get_user_fban(fed_id, str(user_id))
        if user_name is False:
            await send_message(
                msg, f"Fed {fed_id} not found!", parse_mode=ParseMode.MARKDOWN
            )
            return
        user_name = user_name or "He/she"
        banned_at = (
            time.strftime("%d/%m/%Y", time.localtime(banned_at))
            if banned_at
            else "Unavailable"
        )
        if not reason:
            await send_message(msg, f"{user_name} is not banned in this federation!")
            return
        await send_message(
            msg,
            f"{user_name} banned in this federation because:\n`{reason}`\n*Banned at:* `{banned_at}`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    user_name, fbanlist = sql.get_user_fbanlist(str(user_id))
    user_name = user_name or "He/she"
    if not fbanlist:
        await send_message(msg, f"{user_name} is not banned in any federation!")
        return

    text = f"{user_name} has been banned in this federation:\n"
    for banned_user, reason in fbanlist:
        text += f"- `{banned_user}`: {reason[:20]}\n"
    text += "\nIf you want to find out more about the reasons for Fedban specifically, use /fbanstat <FedID>"
    await send_message(msg, text, parse_mode=ParseMode.MARKDOWN)


@on_message(*disableable("fbanstat"), chained=True)
async def fed_ban_stat(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    if not args:
        await message.reply_text("Usage: /fbanstat <FedID> or /fbanstat <user> <FedID>")
        return

    if len(args) >= 2:
        user_id = await extract_user(message, [args[0]])
        if user_id is None:
            await message.reply_text("That is not a valid user.")
            return
        fed_id = args[1]
    else:
        user_id = message.from_user.id
        fed_id = args[0]
    info = sql.get_fed_info(fed_id)
    if not info:
        await message.reply_text(f"Fed {fed_id} not found!")
        return

    _name, reason, banned_at = sql.get_user_fban(fed_id, user_id)
    subject = "This user" if user_id != message.from_user.id else "You"
    if not reason:
        await message.reply_text(f"{subject} are not banned in this federation!")
        return

    banned_at = (
        time.strftime("%d/%m/%Y", time.localtime(banned_at))
        if banned_at
        else "Unavailable"
    )
    await message.reply_text(
        f"{subject} are banned in this federation because:\n`{reason}`\n"
        f"*Banned at:* `{banned_at}`",
        parse_mode=ParseMode.MARKDOWN,
    )


@on_message(filters.command("setfedlog"), chained=True)
async def set_fed_log(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user

    if chat.type == ChatType.PRIVATE:
        await send_message(
            message,
            "This command works only in groups, not in PM.",
        )
        return

    if args:
        fed_id = args[0]
        fedinfo = sql.get_fed_info(fed_id)
        if not fedinfo:
            await send_message(message, "This Federation does not exist!")
            return
    else:
        if chat.type == ChatType.CHANNEL:
            await send_message(
                message,
                "To set a federation log in a channel, use /setfedlog <FedID>.",
            )
            return
        owned = sql.get_user_owner_fed_full(user.id)
        if not owned:
            await send_message(message, "You do not own a federation.")
            return
        fed_id = owned[0]["fed_id"]
        fedinfo = sql.get_fed_info(fed_id)

    isowner = is_user_fed_owner(fed_id, user.id)
    if not isowner:
        await send_message(
            message,
            "Only federation creator can set federation logs.",
        )
        return

    if chat.type == ChatType.CHANNEL:
        await send_message(
            message,
            "Click the button below to confirm you are the owner of federation `{}` and set this channel as its log.".format(
                fedinfo["fname"]
            ),
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="Confirm federation log",
                            callback_data=f"fedlogset_{fed_id}",
                        )
                    ]
                ]
            ),
        )
        return

    setlog = sql.set_fed_log(fed_id, chat.id)
    if setlog:
        await send_message(
            message,
            "Federation log `{}` has been set to {}".format(
                fedinfo["fname"],
                chat.title,
            ),
            parse_mode=ParseMode.MARKDOWN,
        )


@on_message(filters.command("unsetfedlog"), chained=True)
async def unset_fed_log(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user

    if args:
        fed_id = args[0]
        fedinfo = sql.get_fed_info(fed_id)
        if not fedinfo:
            await send_message(message, "This Federation does not exist!")
            return
    else:
        if chat.type == ChatType.CHANNEL:
            await send_message(
                message,
                "To unset a federation log in a channel, use /unsetfedlog <FedID>.",
            )
            return
        owned = sql.get_user_owner_fed_full(user.id)
        if not owned:
            await send_message(message, "You do not own a federation.")
            return
        fed_id = owned[0]["fed_id"]
        fedinfo = sql.get_fed_info(fed_id)

    isowner = is_user_fed_owner(fed_id, user.id)
    if not isowner:
        await send_message(
            message,
            "Only federation creator can unset federation logs.",
        )
        return

    if chat.type == ChatType.CHANNEL:
        await send_message(
            message,
            "Click the button below to confirm you are the owner of federation `{}` and remove this channel as its log.".format(
                fedinfo["fname"]
            ),
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="Confirm unset federation log",
                            callback_data=f"fedlogunset_{fed_id}",
                        )
                    ]
                ]
            ),
        )
        return

    setlog = sql.set_fed_log(fed_id, None)
    if setlog:
        title = chat.title or "this chat"
        await send_message(
            message,
            "Federation log `{}` has been revoked on {}".format(
                fedinfo["fname"],
                title,
            ),
            parse_mode=ParseMode.MARKDOWN,
        )


@on_message(filters.command("subfed"), chained=True)
async def subs_feds(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user

    if chat.type == ChatType.PRIVATE:
        await send_message(
            message,
            "This command works only in groups, not in PM.",
        )
        return

    fed_id = sql.get_fed_id(chat.id)
    if not fed_id:
        await send_message(message, "This group is not in any federation!")
        return
    fedinfo = sql.get_fed_info(fed_id)

    if is_user_fed_owner(fed_id, user.id) is False:
        await send_message(message, "Only fed owner can do this!")
        return

    if args:
        getfed = sql.search_fed_by_id(args[0])
        if getfed is False:
            await send_message(
                message,
                "Please enter a valid federation id.",
            )
            return
        subfed = sql.subs_fed(args[0], fed_id)
        if subfed:
            await send_message(
                message,
                "Federation `{}` has subscribe the federation `{}`. Every time there is a Fedban from that federation, this federation will also banned that user.".format(
                    fedinfo["fname"],
                    getfed["fname"],
                ),
                parse_mode=ParseMode.MARKDOWN,
            )
            get_fedlog = await sql.get_fed_log(args[0])
            if get_fedlog:
                if int(get_fedlog) != int(chat.id):
                    await _notify(
                        client,
                        get_fedlog,
                        "Federation `{}` has subscribe the federation `{}`".format(
                            fedinfo["fname"],
                            getfed["fname"],
                        ),
                        parse_mode=ParseMode.MARKDOWN,
                        message_thread_id=(
                            message.message_thread_id if chat.is_forum else None
                        ),
                    )
        else:
            await send_message(
                message,
                "Federation `{}` already subscribe the federation `{}`.".format(
                    fedinfo["fname"],
                    getfed["fname"],
                ),
                parse_mode=ParseMode.MARKDOWN,
            )
    else:
        await send_message(
            message,
            "You have not provided your federated ID!",
        )


@on_message(filters.command("unsubfed"), chained=True)
async def unsubs_feds(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user

    if chat.type == ChatType.PRIVATE:
        await send_message(
            message,
            "This command works only in groups, not in PM.",
        )
        return

    fed_id = sql.get_fed_id(chat.id)
    if not fed_id:
        await send_message(message, "This group is not in any federation!")
        return
    fedinfo = sql.get_fed_info(fed_id)

    if is_user_fed_owner(fed_id, user.id) is False:
        await send_message(message, "Only fed owner can do this!")
        return

    if args:
        getfed = sql.search_fed_by_id(args[0])
        if getfed is False:
            await send_message(
                message,
                "Please enter a valid federation id.",
            )
            return
        subfed = sql.unsubs_fed(args[0], fed_id)
        if subfed:
            await send_message(
                message,
                "Federation `{}` now unsubscribe fed `{}`.".format(
                    fedinfo["fname"],
                    getfed["fname"],
                ),
                parse_mode=ParseMode.MARKDOWN,
            )
            get_fedlog = await sql.get_fed_log(args[0])
            if get_fedlog:
                if int(get_fedlog) != int(chat.id):
                    await _notify(
                        client,
                        get_fedlog,
                        "Federation `{}` has unsubscribe fed `{}`.".format(
                            fedinfo["fname"],
                            getfed["fname"],
                        ),
                        parse_mode=ParseMode.MARKDOWN,
                        message_thread_id=(
                            message.message_thread_id if chat.is_forum else None
                        ),
                    )
        else:
            await send_message(
                message,
                "Federation `{}` is not subscribing `{}`.".format(
                    fedinfo["fname"],
                    getfed["fname"],
                ),
                parse_mode=ParseMode.MARKDOWN,
            )
    else:
        await send_message(
            message,
            "You have not provided your federated ID!",
        )


@on_message(filters.command("fedsubs"), chained=True)
async def get_myfedsubs(client, message: Message):
    chat = message.chat
    user = message.from_user

    if chat.type == ChatType.PRIVATE:
        await send_message(
            message,
            "This command works only in groups, not in PM.",
        )
        return

    fed_id = sql.get_fed_id(chat.id)
    if not fed_id:
        await send_message(message, "This group is not in any federation!")
        return
    fedinfo = sql.get_fed_info(fed_id)

    if is_user_fed_owner(fed_id, user.id) is False:
        await send_message(message, "Only fed owner can do this!")
        return

    try:
        getmy = sql.get_mysubs(fed_id)
    except SQLAlchemyError:
        LOGGER.exception("Unable to read the subscription list for fed %s", fed_id)
        getmy = []

    if len(getmy) == 0:
        await send_message(
            message,
            "Federation `{}` is not subscribing any federation.".format(
                fedinfo["fname"],
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    else:
        listfed = "Federation `{}` is subscribing federation:\n".format(
            fedinfo["fname"],
        )
        for x in getmy:
            listfed += "- `{}`\n".format(x)
        listfed += (
            "\nTo get fed info `/fedinfo <fedid>`. To unsubscribe `/unsubfed <fedid>`."
        )
        await send_message(message, listfed, parse_mode=ParseMode.MARKDOWN)


@on_message(filters.command("myfeds"), chained=True)
async def get_myfeds_list(client, message: Message):
    user = message.from_user

    fedowner = sql.get_user_owner_fed_full(user.id)
    if fedowner:
        text = "*You are owner of feds:\n*"
        for f in fedowner:
            text += "- `{}`: *{}*\n".format(f["fed_id"], f["fed"]["fname"])
    else:
        text = "*You are not have any feds!*"
    await send_message(message, text, parse_mode=ParseMode.MARKDOWN)


def is_user_fed_admin(fed_id, user_id):
    fed_admins = sql.all_fed_users(fed_id)
    if fed_admins is False:
        return False
    return bool(int(user_id) in fed_admins or int(user_id) == OWNER_ID)


def is_user_fed_owner(fed_id, user_id):
    getsql = sql.get_fed_info(fed_id)
    if getsql is False:
        return False
    getfedowner = ast.literal_eval(getsql["fusers"])
    if getfedowner is None or getfedowner is False:
        return False
    getfedowner = getfedowner["owner"]
    return bool(str(user_id) == getfedowner or int(user_id) == OWNER_ID)


async def _enforce_fban(client, chat, user, *, notify: bool = True):
    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return False
    if not user or getattr(user, "is_bot", False):
        return False
    if user.id in (ChatID.ANONYMOUS_ADMIN, ChatID.SERVICE_CHAT, OWNER_ID):
        return False
    if int(user.id) in SUDO_USERS:
        return False

    fed_id = sql.get_fed_id(chat.id)
    if not fed_id:
        return False

    fban, reason, _fbantime = sql.get_fban_user(fed_id, user.id)
    source_fed = fed_id
    if not fban:
        for subfed_id in sql.get_mysubs(fed_id):
            fban, reason, _fbantime = sql.get_fban_user(subfed_id, user.id)
            if fban:
                source_fed = subfed_id
                break
    if not fban:
        return False

    if is_user_fed_owner(source_fed, user.id) or is_user_fed_admin(source_fed, user.id):
        return False

    try:
        member = await client.get_chat_member(chat.id, user.id)
        if member.status in (ChatMemberStatus.BANNED, "banned"):
            return False
    except RPCError:
        pass

    try:
        await client.ban_chat_member(chat.id, user.id)
    except RPCError:
        return False

    if not notify:
        return True

    quiet = await asyncio.to_thread(
        toggle_sql.is_toggle_on, chat.id, toggle_sql.QUIET_FED
    )
    if quiet:
        return True

    fedinfo = sql.get_fed_info(source_fed) or {}
    fed_name = html.escape(str(fedinfo.get("fname") or source_fed))
    user_name = user.first_name or str(user.id)
    text = (
        f"{mention_html(user.id, user_name)} is banned in federation "
        f"<b>{fed_name}</b> and has been banned."
    )
    if reason:
        text += f"\n<b>Reason:</b> {html.escape(str(reason))}"
    await _notify(client, chat.id, text, parse_mode=ParseMode.HTML)
    return True


@app.on_chat_member_updated(filters.group)
async def fed_enforce_on_member_update(client, member: ChatMemberUpdated):
    try:
        if not member.new_chat_member or member.new_chat_member.status in {
            ChatMemberStatus.BANNED,
            ChatMemberStatus.LEFT,
            ChatMemberStatus.RESTRICTED,
            "banned",
            "left",
            "restricted",
        }:
            return
        user = member.new_chat_member.user
        if not user:
            return
        await _enforce_fban(client, member.chat, user)
    except Exception:
        LOGGER.exception("fed enforcement (member update) failed")


@on_message(filters.group & filters.incoming, chained=True)
async def fed_enforce_on_message(client, message: Message):
    try:
        user = message.from_user
        if not user:
            return
        await _enforce_fban(client, message.chat, user)
    except Exception:
        LOGGER.exception("fed enforcement (message) failed")


# There's no handler for this yet, but updating for v12 in case it's used


def __stats__():
    all_fbanned = sql.get_all_fban_users_global()
    all_feds = sql.get_all_feds_users_global()
    return "• {} banned users across {} Federations".format(
        len(all_fbanned),
        len(all_feds),
    )


def __user_info__(user_id, chat_id):
    fed_id = sql.get_fed_id(chat_id)
    if not fed_id:
        return ""
    info = sql.get_fed_info(fed_id)
    if not info:
        return ""
    fban, fbanreason, _fbantime = sql.get_fban_user(fed_id, user_id)
    infoname = info.get("fname", fed_id)

    if str(info.get("owner")) == str(user_id):
        return "Federation owner of: <b>{}</b>.".format(html.escape(str(infoname)))
    if is_user_fed_admin(fed_id, user_id):
        return "Federation admin of: <b>{}</b>.".format(html.escape(str(infoname)))
    if fban:
        text = "Federation banned: <b>Yes</b>"
        if fbanreason:
            text += "\n<b>Reason:</b> {}".format(html.escape(str(fbanreason)))
        return text
    return "Federation banned: <b>No</b>"


def put_chat(chat_id, value, chat_data):
    if value is False:
        status = False
    else:
        status = True
    chat_data[chat_id] = {"federation": {"status": status, "value": value}}


def get_chat(chat_id, chat_data):
    try:
        value = chat_data[chat_id]["federation"]
        return value
    except KeyError:
        return {"status": False, "value": False}


@on_message(filters.command("fedownerhelp"), chained=True)
async def fed_owner_help(client, message: Message):
    await message.reply_text(
        """Fed owner only:
/newfed <fed\\_name>: Create a federation. One per user.
/renamefed <fed\\_id> <new\\_fed\\_name>: Rename a federation.
/delfed <fed\\_id>: Delete a federation and its data. Banned users stay banned.
/fpromote <user>, /fedpromote <user>: Make a user a federation admin.
/fdemote <user>, /feddemote <user>: Demote a federation admin.
/feddemoteme <fed\\_id>: Give up your own federation admin rank.
/fedreason <on/off>: Require a reason on every fedban. In PM, add the fed ID.
/subfed <fed\\_id>: Subscribe to a federation. Bans there also apply in your federation.
/unsubfed <fed\\_id>: Unsubscribe from a federation.
/setfedlog <fed\\_id>: Set this group as the federation log.
/unsetfedlog <fed\\_id>: Remove this group as the federation log.
/fbroadcast <message>: Broadcast a message to all groups in your federation.
/fedsubs: Show the federations your group is subscribed to. This command is currently broken.""",
        parse_mode=ParseMode.MARKDOWN,
    )


@on_message(filters.command("fedadminhelp"), chained=True)
async def fed_admin_help(client, message: Message):
    await message.reply_text(
        """Federation admins:
/fban <user> <reason>: Fed-ban a user.
/unfban <user> <reason>: Remove a federation ban.
/fedinfo <fed\\_id>: Show information about a federation.
/joinfed <fed\\_id>: Join a federation. Chat owners only. A chat can be in one federation.
/leavefed <fed\\_id>: Leave a federation. Chat owners only.
/setfrules <rules>: Set federation rules.
/clearfrules, /clearrules: Clear federation rules.
/fedadmins: Show federation admins.
/fbanlist <csv|minicsv|json>: Show all users banned in the federation, optionally as a file.
/quietfed <on/off>: Hide federation join and leave notices in this chat.
/fedchats: Show all chats in the federation.
/chatfed: Show the federation this chat belongs to.\n""",
        parse_mode=ParseMode.MARKDOWN,
    )


@on_message(filters.command("feduserhelp"), chained=True)
async def fed_user_help(client, message: Message):
    await message.reply_text(
        """Any user:
/fedstat <user>: Check whether a user is fed-banned anywhere.
/fbanstat <fed\\_id>: Show the reason and date for your fedban in that federation.
/fednotif <on/off>: Turn federation ban and unban notifications in PM on or off.
/frules: Show the federation rules.\n""",
        parse_mode=ParseMode.MARKDOWN,
    )


__mod_name__ = "Feds"

__help__ = """
Commands:
/fedownerhelp: Show help for creating and owning federations.
/fedadminhelp: Show help for federation administration.
/feduserhelp: Show help for commands anyone can use.
/fedstat <user>: Check a user's federation bans.
/fbanstat <FedID>: Show the reason and date for your fedban in a federation.

Federation admin only:
/fpromote <user>, /fedpromote <user>: Promote a federation admin.
/fdemote <user>, /feddemote <user>: Demote a federation admin.
/fbanlist <csv|minicsv|json>: Export the federation ban list.
/quietfed <on|off>: Hide federation join and leave notices in this chat.
/clearfrules, /clearrules: Clear federation rules.

Federation owner only:
/feddemoteme <FedID>: Give up your own federation admin rank.
/fedreason <on|off>: Require a reason on every fedban.

A federation shares bans across all your groups. You can also assign federation admins to ban spammers in the groups you protect.
"""


def __migrate__(old_chat_id, new_chat_id):
    sql.migrate_chat(old_chat_id, new_chat_id)
