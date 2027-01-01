import asyncio
import re
import time

from pyrogram import filters
from pyrogram.enums import ButtonStyle, ChatMemberStatus, ChatType, ParseMode
from pyrogram.errors import RPCError
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

import Database.sql.connection_sql as sql
from Mikobot import DEV_USERS, SUDO_USERS
from Mikobot.events import on_callback, on_message
from Mikobot.plugins.helper_funcs import chat_status
from Mikobot.plugins.helper_funcs.alternate import send_message, typing_action

check_admin = chat_status.check_admin


@on_message(filters.command("allowconnect"), chained=True)
@check_admin(is_user=True)
@typing_action
async def allow_connections(client, message: Message):
    chat = message.chat
    args = message.command[1:] if len(message.command) > 1 else []

    if chat.type != ChatType.PRIVATE:
        if len(args) >= 1:
            var = args[0]
            if var == "no":
                await asyncio.to_thread(sql.set_allow_connect_to_chat, chat.id, False)
                await send_message(
                    message,
                    "Connection has been disabled for this chat.",
                )
            elif var == "yes":
                await asyncio.to_thread(sql.set_allow_connect_to_chat, chat.id, True)
                await send_message(
                    message,
                    "Connection has been enabled for this chat.",
                )
            else:
                await send_message(
                    message,
                    "Enter yes or no.",
                    parse_mode=ParseMode.MARKDOWN,
                )
        else:
            get_settings = await asyncio.to_thread(sql.allow_connect_to_chat, chat.id)
            if get_settings:
                await send_message(
                    message,
                    "Members may connect to this group.",
                    parse_mode=ParseMode.MARKDOWN,
                )
            else:
                await send_message(
                    message,
                    "Members may not connect to this group.",
                    parse_mode=ParseMode.MARKDOWN,
                )
    else:
        await send_message(
            message,
            "Use this command in a group, not in PM.",
        )


@on_message(filters.command("connection"), chained=True)
@typing_action
async def connection_chat(client, message: Message):
    chat = message.chat
    user = message.from_user

    conn = await connected(client, message, chat, user.id, need_admin=True)

    if conn:
        chat_obj = await client.get_chat(conn)
        chat_name = chat_obj.title
    else:
        if message.chat.type != ChatType.PRIVATE:
            return
        chat_name = message.chat.title

    if conn:
        text = "You are currently connected to {}.\n".format(chat_name)
    else:
        text = "You are currently not connected in any group.\n"
    await send_message(message, text, parse_mode=ParseMode.MARKDOWN)


@on_message(filters.command("reconnect"), chained=True)
@typing_action
async def reconnect_chat(client, message: Message):
    if message.chat.type != ChatType.PRIVATE:
        await send_message(message, "Use this command in my private chat.")
        return
    history = await asyncio.to_thread(sql.get_history_conn, message.from_user.id)
    if not history:
        await send_message(message, "You have no recent connections.")
        return
    chat_id = int(max(history.values(), key=lambda item: item["conn_time"])["chat_id"])
    try:
        member = await client.get_chat_member(chat_id, message.from_user.id)
        chat = await client.get_chat(chat_id)
    except RPCError:
        await send_message(message, "That chat is no longer available.")
        return
    if member.status not in (
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.OWNER,
    ):
        await send_message(message, "Connections to this chat are not allowed.")
        return
    if not await asyncio.to_thread(sql.connect, message.from_user.id, chat_id):
        await send_message(message, "Connection failed.")
        return
    await send_message(
        message,
        f"Reconnected to *{chat.title}*.",
        parse_mode=ParseMode.MARKDOWN,
    )


@on_message(filters.command("connect"), chained=True)
@typing_action
async def connect_chat(client, message: Message):
    chat = message.chat
    user = message.from_user
    args = message.command[1:] if len(message.command) > 1 else []

    if message.chat.type == ChatType.PRIVATE:
        if args and len(args) >= 1:
            try:
                target_chat = int(args[0])
                getstatusadmin = await client.get_chat_member(
                    target_chat,
                    message.from_user.id,
                )
            except ValueError:
                try:
                    target_chat = str(args[0])
                    get_chat = await client.get_chat(target_chat)
                    target_chat = get_chat.id
                    getstatusadmin = await client.get_chat_member(
                        target_chat,
                        message.from_user.id,
                    )
                except RPCError:
                    await send_message(message, "Invalid chat ID.")
                    return
            except RPCError:
                await send_message(message, "Invalid chat ID.")
                return

            isadmin = getstatusadmin.status in (
                ChatMemberStatus.ADMINISTRATOR,
                ChatMemberStatus.OWNER,
            )
            ismember = getstatusadmin.status == ChatMemberStatus.MEMBER
            isallow = await asyncio.to_thread(sql.allow_connect_to_chat, target_chat)

            if (isadmin) or (isallow and ismember) or (user.id in SUDO_USERS):
                connection_status = await asyncio.to_thread(
                    sql.connect,
                    message.from_user.id,
                    target_chat,
                )
                if connection_status:
                    conn = await connected(
                        client, message, chat, user.id, need_admin=False
                    )
                    conn_chat = await client.get_chat(conn)
                    chat_name = conn_chat.title
                    await send_message(
                        message,
                        "Successfully connected to *{}*. Use /helpconnect to check available commands.".format(
                            chat_name,
                        ),
                        parse_mode=ParseMode.MARKDOWN,
                    )
                    await asyncio.to_thread(
                        sql.add_history_conn, user.id, str(conn_chat.id), chat_name
                    )
                else:
                    await send_message(message, "Connection failed.")
            else:
                await send_message(
                    message,
                    "Connections to this chat are not allowed.",
                )
        else:
            gethistory = await asyncio.to_thread(sql.get_history_conn, user.id)
            if gethistory:
                buttons = [
                    InlineKeyboardButton(
                        text="❎ Close Button",
                        callback_data="connect_close",
                        style=ButtonStyle.DEFAULT,
                    ),
                    InlineKeyboardButton(
                        text="🧹 Clear History",
                        callback_data="connect_clear",
                        style=ButtonStyle.DANGER,
                    ),
                ]
            else:
                buttons = []
            conn = await connected(client, message, chat, user.id, need_admin=False)
            if conn:
                connectedchat = await client.get_chat(conn)
                text = "You are currently connected to *{}* (`{}`)".format(
                    connectedchat.title,
                    conn,
                )
                buttons.append(
                    InlineKeyboardButton(
                        text="🔌 Disconnect",
                        callback_data="connect_disconnect",
                        style=ButtonStyle.DANGER,
                    ),
                )
            else:
                text = "Write the chat ID or tag to connect!"
            if gethistory:
                text += "\n\n*Connection History:*\n"
                text += "╒═══「 *Info* 」\n"
                text += "│  Sorted: `Newest`\n"
                text += "│\n"
                buttons = [buttons]
                for history in sorted(
                    gethistory.values(),
                    key=lambda item: item["conn_time"],
                    reverse=True,
                ):
                    htime = time.strftime(
                        "%d/%m/%Y", time.localtime(history["conn_time"])
                    )
                    text += "╞═「 *{}* 」\n│   `{}`\n│   `{}`\n".format(
                        history["chat_name"],
                        history["chat_id"],
                        htime,
                    )
                    text += "│\n"
                    buttons.append(
                        [
                            InlineKeyboardButton(
                                text=history["chat_name"],
                                callback_data="connect({})".format(
                                    history["chat_id"],
                                ),
                                style=ButtonStyle.SUCCESS,
                            ),
                        ],
                    )
                text += "╘══「 Total {} Chats 」".format(
                    (
                        str(len(gethistory)) + " (max)"
                        if len(gethistory) == 5
                        else str(len(gethistory))
                    ),
                )
                conn_hist = InlineKeyboardMarkup(inline_keyboard=buttons)
            elif buttons:
                conn_hist = InlineKeyboardMarkup(inline_keyboard=[buttons])
            else:
                conn_hist = None
            await send_message(
                message,
                text,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=conn_hist,
            )

    else:
        getstatusadmin = await client.get_chat_member(
            chat.id,
            message.from_user.id,
        )
        isadmin = getstatusadmin.status in (
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.OWNER,
        )
        ismember = getstatusadmin.status == ChatMemberStatus.MEMBER
        isallow = await asyncio.to_thread(sql.allow_connect_to_chat, chat.id)
        if (isadmin) or (isallow and ismember) or (user.id in SUDO_USERS):
            connection_status = await asyncio.to_thread(
                sql.connect, message.from_user.id, chat.id
            )
            if connection_status:
                chat_obj = await client.get_chat(chat.id)
                chat_name = chat_obj.title
                await send_message(
                    message,
                    "Successfully connected to *{}*.".format(chat_name),
                    parse_mode=ParseMode.MARKDOWN,
                )
                try:
                    await asyncio.to_thread(
                        sql.add_history_conn, user.id, str(chat.id), chat_name
                    )
                    await client.send_message(
                        message.from_user.id,
                        "You are connected to *{}*. \nUse `/helpconnect` to check available commands.".format(
                            chat_name,
                        ),
                        parse_mode=ParseMode.MARKDOWN,
                    )
                except RPCError:
                    pass
            else:
                await send_message(message, "Connection failed.")
        else:
            await send_message(
                message,
                "Connections to this chat are not allowed.",
            )


@on_message(filters.command("disconnect"), chained=True)
async def disconnect_chat(client, message: Message):
    if message.chat.type == ChatType.PRIVATE:
        disconnection_status = await asyncio.to_thread(
            sql.disconnect, message.from_user.id
        )
        if disconnection_status:
            sql.disconnected_chat = await send_message(
                message,
                "Disconnected from the chat.",
            )
        else:
            await send_message(message, "You are not connected.")
    else:
        await send_message(message, "This command is available only in PM.")


async def connected(client_obj, message: Message, chat, user_id, need_admin=True):
    """Resolve the caller's linked chat, replying and disconnecting when not allowed."""
    user = message.from_user

    if chat.type != ChatType.PRIVATE:
        return False

    connection = await asyncio.to_thread(sql.get_connected_chat, user_id)
    if not connection:
        return False

    conn_id = connection.chat_id
    try:
        getstatusadmin = await client_obj.get_chat_member(conn_id, user.id)
    except RPCError:
        await send_message(
            message,
            "I couldn't verify your access to the connected chat.\nI've disconnected you.",
        )
        await asyncio.to_thread(sql.disconnect, user_id)
        return False

    isadmin = getstatusadmin.status in (
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.OWNER,
    )
    ismember = getstatusadmin.status == ChatMemberStatus.MEMBER
    isallow = await asyncio.to_thread(sql.allow_connect_to_chat, conn_id)

    if (
        (isadmin)
        or (isallow and ismember)
        or (user.id in SUDO_USERS)
        or (user.id in DEV_USERS)
    ):
        if need_admin is True:
            if isadmin or user_id in SUDO_USERS or user.id in DEV_USERS:
                return conn_id
            await send_message(
                message,
                "You must be an admin in the connected group.",
            )
            return False
        return conn_id

    await send_message(
        message,
        "The group changed the connection rights or you are no longer an admin.\nI've disconnected you.",
    )
    await asyncio.to_thread(sql.disconnect, user_id)
    return False


CONN_HELP = """
Actions are available with connected groups:
 • View and edit Notes.
 • View and edit Filters.
 • Get invite link of chat.
 • Set and control AntiFlood settings.
 • Set and control Blacklist settings.
 • Set Locks and Unlocks in chat.
 • Enable and Disable commands in chat.
 • Export and Imports of chat backup.
 """


@on_message(filters.command("helpconnect"), chained=True)
async def help_connect_chat(client, message: Message):
    if message.chat.type != ChatType.PRIVATE:
        await send_message(message, "PM me with that command to get help.")
        return
    else:
        await send_message(message, CONN_HELP, parse_mode=ParseMode.MARKDOWN)


@on_callback(
    filters.regex(r"^(?:connect\(-?\d+\)|connect_(?:disconnect|clear|close))$"),
    chained=True,
)
async def connect_button(client, query: CallbackQuery):
    chat = query.message.chat
    user = query.from_user

    disconnect_match = query.data == "connect_disconnect"
    clear_match = query.data == "connect_clear"
    connect_close = query.data == "connect_close"

    if connect_match := re.match(r"connect\((.+?)\)", query.data):
        target_chat = int(connect_match.group(1))
        try:
            getstatusadmin = await client.get_chat_member(
                target_chat, query.from_user.id
            )
        except RPCError:
            await query.answer(
                "I couldn't verify your access to that chat.",
                show_alert=True,
            )
            return
        isadmin = getstatusadmin.status in (
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.OWNER,
        )
        ismember = getstatusadmin.status == ChatMemberStatus.MEMBER
        isallow = await asyncio.to_thread(sql.allow_connect_to_chat, target_chat)

        if (isadmin) or (isallow and ismember) or (user.id in SUDO_USERS):
            connection_status = await asyncio.to_thread(
                sql.connect, query.from_user.id, target_chat
            )

            if connection_status:
                conn = await connected(
                    client, query.message, chat, user.id, need_admin=False
                )
                if not conn:
                    await query.answer("Connection failed.", show_alert=True)
                    return
                try:
                    conn_chat = await client.get_chat(conn)
                except RPCError:
                    await query.answer("Connection failed.", show_alert=True)
                    return
                chat_name = conn_chat.title
                await query.message.edit_text(
                    "Successfully connected to *{}*. Use `/helpconnect` to check available commands.".format(
                        chat_name,
                    ),
                    parse_mode=ParseMode.MARKDOWN,
                )
                await asyncio.to_thread(
                    sql.add_history_conn, user.id, str(conn_chat.id), chat_name
                )
                await query.answer()
            else:
                await query.message.edit_text("Connection failed.")
                await query.answer("Connection failed.", show_alert=True)
        else:
            await query.answer(
                "Connections to this chat are not allowed.",
                show_alert=True,
            )
    elif disconnect_match:
        disconnection_status = await asyncio.to_thread(
            sql.disconnect, query.from_user.id
        )
        if disconnection_status:
            sql.disconnected_chat = await query.message.edit_text(
                "Disconnected from the chat."
            )
            await query.answer()
        else:
            await query.answer(
                "You are not connected.",
                show_alert=True,
            )
    elif clear_match:
        await asyncio.to_thread(sql.clear_history_conn, query.from_user.id)
        await query.message.edit_text("Connection history cleared.")
        await query.answer()
    elif connect_close:
        await query.message.edit_text("Closed. To open again, type /connect")
        await query.answer()
    else:
        await query.answer("Invalid callback data.", show_alert=True)


__mod_name__ = "Connect"

__help__ = """
Commands:
/connect: Connect to a chat. In a group, use /connect; in PM, use /connect <chat id>.
/connection: List connected chats.
/reconnect: Reconnect to the most recently used chat.
/disconnect: Disconnect from a chat.
/helpconnect: List commands available through a connection.

Admin only:
/allowconnect <yes/no>: Allow members to connect to a chat.

Connections let you manage a group's notes and filters from PM without the commands appearing in chat. You must be an admin to add content; any member can view it.
"""


def __migrate__(old_chat_id, new_chat_id):
    sql.migrate_chat(old_chat_id, new_chat_id)
