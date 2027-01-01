import ast
import asyncio
import random
import re
from io import BytesIO

from pyrogram import filters
from pyrogram.enums import ButtonStyle, ChatMemberStatus, ChatType, ParseMode
from pyrogram.errors import RPCError
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    ReplyParameters,
)

import Database.sql.notes_sql as sql
import Database.sql.toggle_sql as toggle_sql
from Mikobot import SUDO_USERS, SUPPORT_CHAT
from Mikobot import app as client
from Mikobot.events import on_callback, on_message
from Mikobot.logger import LOGGER
from Mikobot.plugins.disable import disableable
from Mikobot.plugins.helper_funcs.chat_status import (
    check_admin,
    connection_status,
    is_user_admin,
)
from Mikobot.plugins.helper_funcs.misc import build_keyboard, revert_buttons
from Mikobot.plugins.helper_funcs.msg_types import get_note_type, video_note_sender
from Mikobot.plugins.helper_funcs.string_handling import (
    escape_invalid_curly_brackets,
    markdown_to_html,
)
from Mikobot.plugins.rules import rules_button
from Mikobot.utils.consts import MessageLimit
from Mikobot.utils.parser import (
    escape_markdown,
    extract_format_fillings,
    extract_rules_filling,
    mention_markdown,
)

from .cust_filters import MessageHandlerChecker

VALID_NOTE_FORMATTERS = (
    "first",
    "last",
    "fullname",
    "username",
    "id",
    "chatname",
    "mention",
)

FILE_MATCHER = re.compile(r"^###file_id(!photo)?###:(.*?)(?:\s|$)")
STICKER_MATCHER = re.compile(r"^###sticker(!photo)?###:")
BUTTON_MATCHER = re.compile(r"^###button(!photo)?###:(.*?)(?:\s|$)")
MYFILE_MATCHER = re.compile(r"^###file(!photo)?###:")
MYPHOTO_MATCHER = re.compile(r"^###photo(!photo)?###:")
MYAUDIO_MATCHER = re.compile(r"^###audio(!photo)?###:")
MYVOICE_MATCHER = re.compile(r"^###voice(!photo)?###:")
MYVIDEO_MATCHER = re.compile(r"^###video(!photo)?###:")
MYVIDEONOTE_MATCHER = re.compile(r"^###video_note(!photo)?###:")


async def _cleanup_note(sent):
    from Mikobot.plugins.parity_misc import schedule_cleanup

    await schedule_cleanup(sent, "note")


async def get(
    client,
    message: Message,
    notename,
    show_none=True,
    no_format=False,
    connected_chat=None,
    private=False,
):
    # Notes stay grouped by their source chat even when delivered in PM.
    chat = connected_chat or message.chat
    note_chat_id = chat.id
    chat_id = message.from_user.id if private and message.from_user else message.chat.id
    note = sql.get_note(note_chat_id, notename)

    if note:
        if message.from_user and MessageHandlerChecker.check_user(message.from_user.id):
            return
        # Reply in the thread the command targeted, not to the command itself.
        if (
            message.reply_to_message
            and not message.reply_to_message.forum_topic_created
        ):
            reply_id = message.reply_to_message.id
        else:
            reply_id = message.id

        raw_value = note.value or ""
        admin_only = "{admin}" in raw_value
        force_private = "{private}" in raw_value and "{noprivate}" not in raw_value
        force_chat = "{noprivate}" in raw_value
        if force_private:
            private = True
        if force_chat:
            private = False
        if admin_only:
            viewer = message.from_user
            if not viewer or not await is_user_admin(chat, viewer.id):
                return
        raw_value = (
            raw_value.replace("{admin}", "")
            .replace("{noprivate}", "")
            .replace("{private}", "")
        )

        valid_format = escape_invalid_curly_brackets(
            raw_value,
            VALID_NOTE_FORMATTERS,
        )
        if valid_format:
            if not no_format:
                if "%%%" in valid_format:
                    split = valid_format.split("%%%")
                    if all(split):
                        text = random.choice(split)
                    else:
                        text = valid_format
                else:
                    text = valid_format
            else:
                text = valid_format
            from_user = message.from_user
            first_name = (
                from_user.first_name
                if from_user
                else (message.sender_chat.title if message.sender_chat else "User")
            )
            last_name = (from_user.last_name or first_name) if from_user else first_name
            fullname = (
                " ".join([first_name, from_user.last_name])
                if from_user and from_user.last_name
                else first_name
            )
            username = (
                ("@" + from_user.username)
                if from_user and from_user.username
                else (
                    mention_markdown(from_user.id, first_name)
                    if from_user
                    else first_name
                )
            )
            mention = (
                mention_markdown(from_user.id, first_name) if from_user else first_name
            )
            chatname = chat.title if chat.type != ChatType.PRIVATE else first_name
            user_id = (
                from_user.id
                if from_user
                else (message.sender_chat.id if message.sender_chat else 0)
            )
            text = text.format(
                first=escape_markdown(first_name),
                last=escape_markdown(last_name),
                fullname=escape_markdown(fullname),
                username=username,
                mention=mention,
                chatname=escape_markdown(chatname),
                id=user_id,
            )
        else:
            text = ""

        keyb = []
        parseMode = ParseMode.HTML
        buttons = sql.get_buttons(note_chat_id, notename)
        if no_format:
            parseMode = ParseMode.DISABLED
            text += revert_buttons(buttons)
        else:
            keyb = build_keyboard(buttons)

        keyboard = InlineKeyboardMarkup(inline_keyboard=keyb)

        try:
            in_pm = private and bool(message.from_user)
            reply_params = (
                None
                if in_pm
                else (ReplyParameters(message_id=reply_id) if reply_id else None)
            )
            thread_id = (
                None
                if in_pm
                else (message.message_thread_id if chat.is_forum else None)
            )
            raw_send_text = text
            raw_send_text, format_opts = extract_format_fillings(raw_send_text)
            raw_send_text, wants_rules = extract_rules_filling(raw_send_text)
            if wants_rules and not no_format:
                rows = (
                    list(keyboard.inline_keyboard) if keyboard.inline_keyboard else []
                )
                rows.append([rules_button(note_chat_id)])
                keyboard = InlineKeyboardMarkup(inline_keyboard=rows)
            formatted_text = (
                raw_send_text if no_format else markdown_to_html(raw_send_text)
            )
            if note.msgtype in (sql.Types.BUTTON_TEXT, sql.Types.TEXT):
                sent = await client.send_message(
                    chat_id,
                    formatted_text,
                    reply_parameters=reply_params,
                    parse_mode=parseMode,
                    link_preview_options=LinkPreviewOptions(
                        is_disabled=not format_opts["preview"]
                    ),
                    reply_markup=keyboard,
                    message_thread_id=thread_id,
                    disable_notification=format_opts["nonotif"],
                    protect_content=format_opts["protect"],
                )
            else:
                send_kwargs = {
                    "caption": formatted_text,
                    "reply_parameters": reply_params,
                    "parse_mode": parseMode,
                    "reply_markup": keyboard,
                    "message_thread_id": thread_id,
                    "protect_content": format_opts["protect"],
                    "disable_notification": format_opts["nonotif"],
                }
                if note.msgtype in (sql.Types.PHOTO, sql.Types.VIDEO):
                    send_kwargs["has_spoiler"] = format_opts["mediaspoiler"]
                sent = await ENUM_FUNC_MAP[note.msgtype](
                    chat_id,
                    note.file,
                    **send_kwargs,
                )
            await _cleanup_note(sent)

        except RPCError as excp:
            if (
                "entity_mention_user_invalid"
                in str(getattr(excp, "message", None) or excp).lower()
            ):
                await message.reply_text(
                    "I cannot mention a user I have not seen. Forward one of their messages "
                    "so I can tag them.",
                )
            elif FILE_MATCHER.match(note.value):
                await message.reply_text(
                    "This note was imported incorrectly from another bot and cannot be used. "
                    "Save it again. I will remove it from the notes list.",
                )
                sql.rm_note(note_chat_id, notename)
            else:
                await message.reply_text(
                    "This note could not be sent because it is incorrectly formatted. "
                    f"Ask in @{SUPPORT_CHAT} for help.",
                )
                LOGGER.exception(
                    "Could not parse message #%s in chat %s",
                    notename,
                    str(note_chat_id),
                )
                LOGGER.warning("Message was: %s", str(note.value))
        return
    elif show_none:
        await message.reply_text("That note does not exist.")


async def _private_notes(message: Message) -> bool:
    if not message.from_user or message.chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
    ):
        return False
    return await asyncio.to_thread(
        toggle_sql.is_toggle_on,
        message.chat.id,
        toggle_sql.PRIVATE_NOTES,
    )


@on_message(filters.command("get"), chained=True)
@connection_status
async def cmd_get(client, message: Message):
    connected_chat = getattr(message, "connected_chat", None)
    args = message.command[1:] if len(message.command) > 1 else []
    private = await _private_notes(message)
    if len(args) >= 2 and args[1].lower() == "noformat":
        await get(
            client,
            message,
            args[0].lower(),
            show_none=True,
            no_format=True,
            connected_chat=connected_chat,
            private=private,
        )
    elif len(args) >= 1:
        await get(
            client,
            message,
            args[0].lower(),
            show_none=True,
            connected_chat=connected_chat,
            private=private,
        )
    else:
        await message.reply_text("Provide a note name.")


@on_message(filters.command("privatenotes"), chained=True)
@check_admin(is_user=True)
async def private_notes(client, message: Message):
    from Mikobot.plugins.parity_misc import handle_toggle

    await handle_toggle(
        client,
        message,
        toggle_sql.PRIVATE_NOTES,
        "Private notes",
    )


@on_message(filters.regex(r"^#[^\s]+"), chained=True)
@connection_status
async def hash_get(client, msg: Message):
    connected_chat = getattr(msg, "connected_chat", None)
    fst_word = (msg.text or "").split()[0]
    no_hash = fst_word[1:].lower()
    await get(
        client,
        msg,
        no_hash,
        show_none=False,
        connected_chat=connected_chat,
        private=await _private_notes(msg),
    )


@on_message(filters.regex(r"^/\d+$"), chained=True)
@connection_status
async def slash_get(client, msg: Message):
    connected_chat = getattr(msg, "connected_chat", None)
    chat = connected_chat or msg.chat
    text, chat_id = msg.text or "", chat.id
    no_slash = text[1:]
    note_list = sql.get_all_chat_notes(chat_id)

    try:
        noteid = note_list[int(no_slash) - 1]
        note_name = str(noteid).strip(">").split()[1]
        await get(
            client,
            msg,
            note_name,
            show_none=False,
            connected_chat=connected_chat,
            private=await _private_notes(msg),
        )
    except IndexError:
        await msg.reply_text("Wrong note ID.")


@on_message(filters.command("save"), chained=True)
@connection_status
@check_admin(is_user=True)
async def save(client, msg: Message):
    chat = getattr(msg, "connected_chat", None) or msg.chat
    chat_id = chat.id
    args = msg.command[1:] if len(msg.command) > 1 else []
    if len(args) < 1:
        await msg.reply_text("Provide a name for the note.")
        return

    note_name, text, data_type, content, buttons = get_note_type(msg)
    note_name = note_name.lower()
    if data_type is None:
        await msg.reply_text("The note has no content.")
        return

    sql.add_note_to_db(
        chat_id,
        note_name,
        text,
        data_type,
        buttons=buttons,
        file=content,
    )

    await msg.reply_text(
        f"Added `{note_name}`.\nGet it with /get `{note_name}` or #{note_name}.",
        parse_mode=ParseMode.MARKDOWN,
    )

    if (
        msg.reply_to_message
        and msg.reply_to_message.from_user
        and msg.reply_to_message.from_user.is_bot
        and not msg.reply_to_message.forum_topic_created
    ):
        if text:
            await msg.reply_text(
                "I cannot save a bot message as-is. I will save the text I can read. "
                "To save the full message, forward it yourself and save that.",
            )
        else:
            await msg.reply_text(
                "I cannot save messages from other bots. Forward the message and "
                "save that instead.",
            )
        return


@on_message(filters.command("clear"), chained=True)
@connection_status
@check_admin(is_user=True)
async def clear(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = getattr(message, "connected_chat", None) or message.chat
    chat_id = chat.id
    if len(args) >= 1:
        notename = args[0].lower()

        if sql.rm_note(chat_id, notename):
            await message.reply_text("Note removed.")
        else:
            await message.reply_text("That is not a saved note.")


@on_message(*disableable("removeallnotes"), chained=True)
async def clearall(client, message: Message):
    chat = message.chat
    user = message.from_user
    member = await client.get_chat_member(chat.id, user.id)
    if member.status != ChatMemberStatus.OWNER and user.id not in SUDO_USERS:
        await message.reply_text(
            "Only the chat owner can clear all notes.",
        )
    else:
        buttons = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Delete all notes",
                        callback_data="notes_rmall",
                        style=ButtonStyle.DANGER,
                    ),
                ],
                [
                    InlineKeyboardButton(
                        text="Cancel",
                        callback_data="notes_cancel",
                        style=ButtonStyle.DEFAULT,
                    )
                ],
            ],
        )
        await message.reply_text(
            f"Delete all notes in {escape_markdown(chat.title)}? This cannot be undone.",
            reply_markup=buttons,
            parse_mode=ParseMode.MARKDOWN,
        )


@on_callback(filters.regex(r"^notes_.*"), chained=True)
async def clearall_btn(client, query: CallbackQuery):
    chat = query.message.chat
    message = query.message
    member = await client.get_chat_member(chat.id, query.from_user.id)
    if query.data == "notes_rmall":
        if member.status == ChatMemberStatus.OWNER or query.from_user.id in SUDO_USERS:
            note_list = sql.get_all_chat_notes(chat.id)
            try:
                for notename in note_list:
                    note = notename.name.lower()
                    sql.rm_note(chat.id, note)
                await message.edit_text("Deleted all notes.")
                await query.answer("Deleted all notes.")
            except RPCError:
                return

        if member.status == ChatMemberStatus.ADMINISTRATOR:
            await query.answer("Only the owner of the chat can do this.")

        if member.status == ChatMemberStatus.MEMBER:
            await query.answer("You need to be an admin to do this.")
    elif query.data == "notes_cancel":
        if member.status == ChatMemberStatus.OWNER or query.from_user.id in SUDO_USERS:
            await message.edit_text("Note deletion cancelled.")
            await query.answer()
            return
        if member.status == ChatMemberStatus.ADMINISTRATOR:
            await query.answer("Only the owner of the chat can do this.")
        if member.status == ChatMemberStatus.MEMBER:
            await query.answer("You need to be an admin to do this.")


@on_message(*disableable(["notes", "saved"], admin_ok=True), chained=True)
@connection_status
async def list_notes(client, message: Message):
    chat = getattr(message, "connected_chat", None) or message.chat
    chat_id = chat.id
    note_list = sql.get_all_chat_notes(chat_id)
    msg = "Get a note with /notenumber or #notename.\n\nID    Note\n"
    for note_id, note in enumerate(note_list, 1):
        if note_id < 10:
            note_name = f"`{note_id:2}.`  `#{(note.name.lower())}`\n"
        else:
            note_name = f"`{note_id}.`  `#{(note.name.lower())}`\n"
        if len(msg) + len(note_name) > MessageLimit.MAX_TEXT_LENGTH:
            await message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)
            msg = ""
        msg += note_name

    if not note_list:
        try:
            await message.reply_text("No notes in this chat.")
        except RPCError:
            await message.reply_text("No notes in this chat.")

    elif len(msg) != 0:
        await message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)


async def __import_data__(chat_id, data, message: Message):
    failures = []
    for notename, notedata in data.get("extra", {}).items():
        match = FILE_MATCHER.match(notedata)
        matchsticker = STICKER_MATCHER.match(notedata)
        matchbtn = BUTTON_MATCHER.match(notedata)
        matchfile = MYFILE_MATCHER.match(notedata)
        matchphoto = MYPHOTO_MATCHER.match(notedata)
        matchaudio = MYAUDIO_MATCHER.match(notedata)
        matchvoice = MYVOICE_MATCHER.match(notedata)
        matchvideo = MYVIDEO_MATCHER.match(notedata)
        matchvn = MYVIDEONOTE_MATCHER.match(notedata)

        if match:
            failures.append(notename)
            notedata = notedata[match.end() :].strip()
            if notedata:
                sql.add_note_to_db(chat_id, notename[1:], notedata, sql.Types.TEXT)
        elif matchsticker:
            content = notedata[matchsticker.end() :].strip()
            if content:
                sql.add_note_to_db(
                    chat_id,
                    notename[1:],
                    notedata,
                    sql.Types.STICKER,
                    file=content,
                )
        elif matchbtn:
            parse = notedata[matchbtn.end() :].strip()
            notedata, _, buttons = parse.partition("<###button###>")
            buttons = ast.literal_eval(buttons)
            if buttons:
                sql.add_note_to_db(
                    chat_id,
                    notename[1:],
                    notedata,
                    sql.Types.BUTTON_TEXT,
                    buttons=buttons,
                )
        elif matchfile:
            file = notedata[matchfile.end() :].strip()
            content, _, notedata = file.partition("<###TYPESPLIT###>")
            if content:
                sql.add_note_to_db(
                    chat_id,
                    notename[1:],
                    notedata,
                    sql.Types.DOCUMENT,
                    file=content,
                )
        elif matchphoto:
            photo = notedata[matchphoto.end() :].strip()
            content, _, notedata = photo.partition("<###TYPESPLIT###>")
            if content:
                sql.add_note_to_db(
                    chat_id,
                    notename[1:],
                    notedata,
                    sql.Types.PHOTO,
                    file=content,
                )
        elif matchaudio:
            audio = notedata[matchaudio.end() :].strip()
            content, _, notedata = audio.partition("<###TYPESPLIT###>")
            if content:
                sql.add_note_to_db(
                    chat_id,
                    notename[1:],
                    notedata,
                    sql.Types.AUDIO,
                    file=content,
                )
        elif matchvoice:
            voice = notedata[matchvoice.end() :].strip()
            content, _, notedata = voice.partition("<###TYPESPLIT###>")
            if content:
                sql.add_note_to_db(
                    chat_id,
                    notename[1:],
                    notedata,
                    sql.Types.VOICE,
                    file=content,
                )
        elif matchvideo:
            video = notedata[matchvideo.end() :].strip()
            content, _, notedata = video.partition("<###TYPESPLIT###>")
            if content:
                sql.add_note_to_db(
                    chat_id,
                    notename[1:],
                    notedata,
                    sql.Types.VIDEO,
                    file=content,
                )
        elif matchvn:
            video_note = notedata[matchvn.end() :].strip()
            content, _, notedata = video_note.partition("<###TYPESPLIT###>")
            if content:
                sql.add_note_to_db(
                    chat_id,
                    notename[1:],
                    notedata,
                    sql.Types.VIDEO_NOTE,
                    file=content,
                )
        else:
            sql.add_note_to_db(chat_id, notename[1:], notedata, sql.Types.TEXT)

    if failures:
        with BytesIO(str.encode("\n".join(failures))) as output:
            output.name = "failed_imports.txt"
            await client.send_document(
                chat_id,
                document=output,
                file_name="failed_imports.txt",
                caption="These files and photos could not be imported from another "
                "client. Telegram's API does not allow it.",
                message_thread_id=(
                    message.message_thread_id if message.chat.is_forum else None
                ),
            )


# Which bot method sends each stored note type.
ENUM_FUNC_MAP = {
    sql.Types.TEXT.value: client.send_message,
    sql.Types.BUTTON_TEXT.value: client.send_message,
    sql.Types.STICKER.value: client.send_sticker,
    sql.Types.DOCUMENT.value: client.send_document,
    sql.Types.PHOTO.value: client.send_photo,
    sql.Types.AUDIO.value: client.send_audio,
    sql.Types.VOICE.value: client.send_voice,
    sql.Types.VIDEO.value: client.send_video,
    sql.Types.VIDEO_NOTE.value: video_note_sender(client),
}


def __stats__():
    return f"• {sql.num_notes()} notes, across {sql.num_chats()} chats."


def __migrate__(old_chat_id, new_chat_id):
    sql.migrate_chat(old_chat_id, new_chat_id)


def __chat_settings__(chat_id, user_id):
    notes = sql.get_all_chat_notes(chat_id)
    return f"There are `{len(notes)}` notes in this chat."


__help__ = """
/get <notename>: Get a saved note.
#<notename>: Get a saved note.
/notes or /saved: List saved notes in this chat.
/number: Get a note by its number in the list.
/get <notename> noformat: Get a note without formatting.

Admin only:
/save <notename> <notedata>: Save text as a note.
/save <notename>: Save the replied message as a note.
Add buttons with markdown link syntax, prefixed with buttonurl:, for example [somelink](buttonurl:example.com).
Separate replies with %%% to make a note pick one at random.
Example:
/save notename
Reply 1
%%%
Reply 2
%%%
Reply 3
/clear <notename>: Delete a note.
/removeallnotes: Delete all notes in the group.
/privatenotes <on|off|status>: Deliver notes in private instead of the group.
Note names are case-insensitive and are saved in lowercase.
"""

__mod_name__ = "Notes"
