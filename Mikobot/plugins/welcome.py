import asyncio
import html
import os
import random
import re
import tempfile
import time
from contextlib import suppress
from datetime import datetime
from functools import partial

import unidecode
from cachetools import TTLCache
from PIL import Image, ImageChops, ImageDraw, ImageFont
from pyrogram import filters
from pyrogram import filters as ft
from pyrogram.enums import (
    ButtonStyle,
    ChatMembersFilter,
    ChatMemberStatus,
    ChatType,
    ParseMode,
)
from pyrogram.enums import ButtonStyle as KButtonStyle
from pyrogram.errors import RPCError
from pyrogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    ReplyParameters,
)
from pyrogram.types import InlineKeyboardButton as IB
from pyrogram.types import InlineKeyboardMarkup as IM

import Database.sql.topics_sql as topics_sql
import Database.sql.welcome_sql as sql
from Database.sql.global_bans_sql import is_user_gbanned
from Database.sql.toggle_sql import dwelcome_off, dwelcome_on, is_dwelcome_on
from Mikobot import (
    ALLOW_CHATS,
    BOT_USERNAME,
    DEV_USERS,
    EVENT_LOGS,
    OWNER_ID,
    SUDO_USERS,
    SUPPORT_STAFF,
    app,
)
from Mikobot import app as client
from Mikobot.events import on_callback, on_message
from Mikobot.logger import LOGGER
from Mikobot.plugins.connection import connected
from Mikobot.plugins.helper_funcs.alternate import typing_action
from Mikobot.plugins.helper_funcs.chat_status import check_admin, is_user_ban_protected
from Mikobot.plugins.helper_funcs.misc import build_keyboard, revert_buttons
from Mikobot.plugins.helper_funcs.msg_types import get_welcome_type, video_note_sender
from Mikobot.plugins.helper_funcs.string_handling import escape_invalid_curly_brackets
from Mikobot.plugins.log_channel import loggable
from Mikobot.plugins.rules import rules_button
from Mikobot.utils.can_restrict import can_restrict
from Mikobot.utils.errors import is_reply_message_invalid
from Mikobot.utils.jobs import job_queue
from Mikobot.utils.parser import (
    escape_markdown,
    extract_format_fillings,
    extract_rules_filling,
    mention_html,
    mention_markdown,
)

VALID_WELCOME_FORMATTERS = [
    "first",
    "last",
    "fullname",
    "username",
    "id",
    "count",
    "chatname",
    "mention",
]


def _mute_permissions(*, can_send_messages: bool = False) -> ChatPermissions:
    return ChatPermissions(
        can_send_messages=can_send_messages,
        can_send_audios=False,
        can_send_documents=False,
        can_send_photos=False,
        can_send_videos=False,
        can_send_video_notes=False,
        can_send_voice_notes=False,
        can_send_other_messages=False,
        can_invite_users=False,
        can_pin_messages=False,
        can_send_polls=False,
        can_change_info=False,
        can_add_web_page_previews=False,
        can_manage_topics=False,
    )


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

VERIFIED_USER_WAITLIST = TTLCache(maxsize=5000, ttl=600)


WELCOME_MESSAGES = TTLCache(maxsize=5000, ttl=86400)


def _sync_circle(pfp, size=(259, 259)):
    pfp = pfp.resize(size, Image.Resampling.LANCZOS).convert("RGBA")
    bigsize = (pfp.size[0] * 3, pfp.size[1] * 3)
    mask = Image.new("L", bigsize, 0)
    draw = ImageDraw.Draw(mask)
    draw.ellipse((0, 0) + bigsize, fill=255)
    mask = mask.resize(pfp.size, Image.Resampling.LANCZOS)
    mask = ImageChops.darker(mask, pfp.split()[-1])
    pfp.putalpha(mask)
    return pfp


def _sync_welcomepic(pic, user, chat, user_id, output_path=None):
    user = unidecode.unidecode(user)
    with Image.open("Extra/bgg.jpg") as source:
        background = source.convert("RGB")
    with Image.open(pic) as source:
        pfp = _sync_circle(source.convert("RGBA"), size=(259, 259))
    pfp_x = 55
    pfp_y = (background.size[1] - pfp.size[1]) // 2 + 38
    draw = ImageDraw.Draw(background)
    font = ImageFont.truetype("Extra/Calistoga-Regular.ttf", 42)
    draw.text(
        (20, background.height - 45), f"{user} [{user_id}]", font=font, fill="white"
    )
    background.paste(pfp, (pfp_x, pfp_y), pfp)
    pfp.close()
    welcome_image_path = output_path or f"downloads/welcome_{user_id}.png"
    background.save(welcome_image_path)
    background.close()
    return welcome_image_path


async def welcomepic(pic, user, chat, user_id, output_path=None):
    return await asyncio.to_thread(
        _sync_welcomepic, pic, user, chat, user_id, output_path
    )


@app.on_chat_member_updated(ft.group)
async def member_has_joined(client, member: ChatMemberUpdated):
    if (
        not member.new_chat_member
        or member.new_chat_member.status
        in {
            ChatMemberStatus.BANNED,
            ChatMemberStatus.LEFT,
            ChatMemberStatus.RESTRICTED,
            "banned",
            "left",
            "restricted",
        }
        or member.old_chat_member
    ):
        return
    user = member.new_chat_member.user if member.new_chat_member else member.from_user
    if user.id in SUPPORT_STAFF:
        await client.send_message(member.chat.id, "Global admin joined the chat.")
        return
    elif user.is_bot:
        return
    else:
        chat_id = member.chat.id
        welcome_enabled = is_dwelcome_on(chat_id)
        if not welcome_enabled:
            return
        prev_msg = WELCOME_MESSAGES.pop(f"welcome-{chat_id}", None)
        if prev_msg is not None:
            try:
                if hasattr(prev_msg, "delete"):
                    await prev_msg.delete()
                else:
                    await client.delete_messages(chat_id, prev_msg)
            except Exception:
                # The stored message may be older than the bot's own reach or
                # already gone; the new welcome still replaces it.
                LOGGER.debug(
                    "Could not delete the previous welcome message in %s", chat_id
                )
        mention = f"<a href='tg://user?id={user.id}'>{user.first_name}</a>"
        joined_date = datetime.now().strftime("%Y.%m. %d %H:%M:%S")
        user_id = user.id
        with tempfile.TemporaryDirectory(prefix="yae-welcome-") as temp_dir:
            try:
                pic = await client.download_media(
                    user.photo.big_file_id,
                    file_name=os.path.join(temp_dir, f"{user_id}.png"),
                )
            except AttributeError:
                pic = "Extra/profilepic.png"
            try:
                welcomeimg = await welcomepic(
                    pic,
                    user.first_name,
                    member.chat.title,
                    user_id,
                    os.path.join(temp_dir, "welcome.png"),
                )
                user_username = user.username if user.username else f"user?id={user.id}"
                inline_keyboard = IM(
                    [
                        [
                            IB(
                                "User profile",
                                url=f"https://t.me/{user_username}",
                                style=KButtonStyle.PRIMARY,
                            )
                        ]
                    ]
                )
                sent = await client.send_photo(
                    member.chat.id,
                    photo=welcomeimg,
                    caption=f"Welcome, {mention}, to {member.chat.title}.\n\nID: {user_id}\nDate joined: {joined_date}",
                    reply_markup=inline_keyboard,
                )
                if sent:
                    WELCOME_MESSAGES[f"welcome-{chat_id}"] = getattr(sent, "id", sent)
            except Exception:
                LOGGER.exception(
                    "Unable to create the welcome image for user %s", user_id
                )


@on_message(filters.command("dwelcome"), chained=True)
@can_restrict
async def toggle_dwelcome(client, message: Message):
    chat_id = message.chat.id
    args = message.command[1:] if len(message.command) > 1 else []
    if not args:
        welcome_enabled = is_dwelcome_on(chat_id)
        await message.reply_text(
            f"Default welcome is currently {'enabled' if welcome_enabled else 'disabled'}."
        )
        return
    arg = args[0].lower()
    if arg in ("on", "yes"):
        if is_dwelcome_on(chat_id):
            await message.reply_text("Default welcome is already enabled")
            return
        dwelcome_on(chat_id)
        await message.reply_text("New default welcome message enabled for this chat.")
    elif arg in ("off", "no"):
        if not is_dwelcome_on(chat_id):
            await message.reply_text("Default welcome is already disabled")
            return
        dwelcome_off(chat_id)
        await message.reply_text("New default welcome disabled for this chat.")
    else:
        await message.reply_text("Usage: /dwelcome [on/off]")


# The service message types Telegram sends into a group, as named by the docs.
SERVICE_TYPES = (
    "join",  # a user joined or was added
    "leave",  # a user left or was removed
    "pin",  # a message was pinned
    "photo",  # the chat photo changed
    "title",  # the chat title changed
    "videochat",  # a video chat started, ended or gained members
    "other",  # payments, proximity alerts, webapps, auto-delete changes
)


def _service_type_of(message: Message):
    """Which service type this message is, or None when it is not one."""
    if message.new_chat_members:
        return "join"
    if message.left_chat_member is not None:
        return "leave"
    if message.new_chat_title is not None:
        return "title"
    if message.new_chat_photo is not None:
        return "photo"
    if message.pinned_message is not None or (
        message.message_thread_id is not None and message.pinned_message
    ):
        return "pin"
    if (
        getattr(message, "video_chat_started", None)
        or getattr(message, "video_chat_ended", None)
        or getattr(message, "video_chat_members_invited", None)
        or getattr(message, "video_chat_scheduled", None)
    ):
        return "videochat"
    return "other"


async def _should_clean(chat_id, message: Message) -> bool:
    """Whether this service message should be deleted for this chat."""
    if not await asyncio.to_thread(sql.clean_service, chat_id):
        return False
    wanted = await asyncio.to_thread(sql.get_service_types, chat_id)
    if not wanted:
        # No type list set: the original all-or-nothing behaviour.
        return True
    return _service_type_of(message) in wanted


async def send(source_message: Message, text: str, keyboard, backup_message):
    chat = source_message.chat

    text, format_opts = extract_format_fillings(text or "")
    text, wants_rules = extract_rules_filling(text)
    backup_message, _ = extract_format_fillings(backup_message or "")
    backup_message, _ = extract_rules_filling(backup_message)

    if wants_rules:
        rules_btn = rules_button(chat.id)
        if keyboard and getattr(keyboard, "inline_keyboard", None):
            merged = list(keyboard.inline_keyboard)
            merged.append([rules_btn])
            keyboard = InlineKeyboardMarkup(inline_keyboard=merged)
        else:
            keyboard = InlineKeyboardMarkup(inline_keyboard=[[rules_btn]])

    async def _send_backup(text: str):
        try:
            return await client.send_message(
                chat.id,
                text,
                parse_mode=ParseMode.MARKDOWN,
                disable_notification=format_opts["nonotif"],
                protect_content=format_opts["protect"],
            )
        except RPCError:
            return await source_message.reply_text(
                text,
                parse_mode=ParseMode.MARKDOWN,
                disable_notification=format_opts["nonotif"],
                protect_content=format_opts["protect"],
            )

    cleanserv = await _should_clean(chat.id, source_message)
    if cleanserv:
        try:
            await client.delete_messages(chat.id, source_message.id)
        except RPCError:
            pass
    # In a forum a greeting has to name a topic, otherwise it lands in General
    # regardless of where the rest of the conversation is.
    thread = await asyncio.to_thread(topics_sql.get_action_topic, chat.id)
    if not chat.is_forum:
        thread = None
    try:
        try:
            msg = await client.send_message(
                chat.id,
                text,
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
                message_thread_id=thread,
                link_preview_options=LinkPreviewOptions(
                    is_disabled=not format_opts["preview"]
                ),
                disable_notification=format_opts["nonotif"],
                protect_content=format_opts["protect"],
            )
        except RPCError:
            msg = await source_message.reply_text(
                text,
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
                link_preview_options=LinkPreviewOptions(
                    is_disabled=not format_opts["preview"]
                ),
                disable_notification=format_opts["nonotif"],
                protect_content=format_opts["protect"],
            )
    except RPCError as excp:
        err_str = str(getattr(excp, "message", None) or excp).lower()
        if is_reply_message_invalid(excp):
            msg = await source_message.reply_text(
                text,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=keyboard,
            )
        elif "button_url_invalid" in err_str or "url_invalid" in err_str:
            msg = await _send_backup(
                backup_message
                + "\nThe current message has an invalid URL in a button. Update it."
            )
        elif "unsupported url protocol" in err_str:
            msg = await _send_backup(
                backup_message
                + "\nThe current message uses URL protocols Telegram does not support. Update it."
            )
        elif "wrong url host" in err_str:
            msg = await _send_backup(
                backup_message + "\nThe current message has invalid URLs. Update it."
            )
            LOGGER.exception("Could not parse welcome message with invalid URL host")
        elif (
            "have no rights to send a message" in err_str
            or "chat_write_forbidden" in err_str
        ):
            return
        else:
            msg = await _send_backup(
                backup_message + "\nThe custom message could not be sent. Update it."
            )
            LOGGER.exception("Failed to send custom welcome message: %s", excp)
    return msg


@on_message(filters.group & filters.new_chat_members, chained=True)
@loggable
async def new_member(client, message: Message):
    chat = message.chat
    user = message.from_user
    msg = message

    should_welc, cust_welcome, cust_content, welc_type = await asyncio.to_thread(
        sql.get_welc_pref, chat.id
    )
    welc_mutes = await asyncio.to_thread(sql.welcome_mutes, chat.id)
    human_checks = await asyncio.to_thread(sql.get_human_checks, user.id, chat.id)

    new_members = message.new_chat_members or []

    for new_mem in new_members:
        if new_mem.id == client.me.id and not ALLOW_CHATS:
            with suppress(RPCError):
                await message.reply_text(
                    "Groups are disabled for {}. Leaving.".format(client.me.first_name)
                )
            await client.leave_chat(message.chat.id)
            return

        welcome_log = None
        res = None
        sent = None
        should_mute = True
        welcome_bool = True
        media_wel = False

        if is_user_gbanned(new_mem.id):
            return

        if should_welc:
            reply = message.id
            cleanserv = await _should_clean(chat.id, message)
            if cleanserv:
                try:
                    await client.delete_messages(chat.id, message.id)
                except RPCError:
                    pass
                reply = None

            if new_mem.id == OWNER_ID:
                await message.reply_text(
                    "The owner joined.",
                )
                welcome_log = (
                    "{}\n#USER_JOINED\nBot owner just joined the group".format(
                        html.escape(chat.title)
                    )
                )
                continue

            elif new_mem.id in DEV_USERS:
                await message.reply_text(
                    "A team member joined.",
                )
                welcome_log = "{}\n#USER_JOINED\nBot dev just joined the group".format(
                    html.escape(chat.title)
                )
                continue

            elif new_mem.id in SUDO_USERS:
                await message.reply_text(
                    "A sudo user joined.",
                )
                welcome_log = (
                    "{}\n#USER_JOINED\nBot sudo user just joined the group".format(
                        html.escape(chat.title)
                    )
                )
                continue

            elif new_mem.id == client.me.id:
                creator = None
                async for x in client.get_chat_members(
                    message.chat.id, filter=ChatMembersFilter.ADMINISTRATORS
                ):
                    if x.status == ChatMemberStatus.OWNER:
                        creator = x.user
                        break
                if creator:
                    reply = """#NEWGROUP \
                        \nID:   `{}` \
                    """.format(chat.id)

                    if chat.title:
                        reply += "\nGroup name:   **{}**".format(
                            escape_markdown(chat.title)
                        )

                    if chat.username:
                        reply += "\nUsername: @{}".format(
                            escape_markdown(chat.username)
                        )

                    reply += "\nCreator ID:   `{}`".format(creator.id)

                    if creator.username:
                        reply += "\nCreator Username: @{}".format(creator.username)

                    if EVENT_LOGS:
                        try:
                            await client.send_message(
                                EVENT_LOGS,
                                reply,
                                parse_mode=ParseMode.MARKDOWN,
                            )
                        except RPCError:
                            LOGGER.warning(
                                "Unable to deliver new group log to EVENT_LOGS",
                                exc_info=True,
                            )
                else:
                    if EVENT_LOGS:
                        try:
                            await client.send_message(
                                EVENT_LOGS,
                                "#NEW_GROUP\n<b>Group name:</b> {}\n<b>ID:</b> <code>{}</code>".format(
                                    html.escape(chat.title),
                                    chat.id,
                                ),
                                parse_mode=ParseMode.HTML,
                            )
                        except RPCError:
                            LOGGER.warning(
                                "Unable to deliver new group log to EVENT_LOGS",
                                exc_info=True,
                            )
                await message.reply_text(
                    "I cannot join this group.",
                )
                continue

            else:
                buttons = await asyncio.to_thread(sql.get_welc_buttons, chat.id)
                keyb = build_keyboard(buttons)

                if welc_type not in (sql.Types.TEXT, sql.Types.BUTTON_TEXT):
                    media_wel = True

                first_name = new_mem.first_name or "PersonWithNoName"

                if cust_welcome:
                    if cust_welcome == sql.DEFAULT_WELCOME:
                        cust_welcome = random.choice(
                            sql.DEFAULT_WELCOME_MESSAGES,
                        ).format(first=escape_markdown(first_name))
                    elif "%%%" in cust_welcome:
                        cust_welcome = random.choice(cust_welcome.split("%%%"))

                    if new_mem.last_name:
                        fullname = escape_markdown(
                            "{} {}".format(first_name, new_mem.last_name)
                        )
                    else:
                        fullname = escape_markdown(first_name)
                    count = await client.get_chat_members_count(chat.id)
                    mention = mention_markdown(new_mem.id, first_name)
                    if new_mem.username:
                        username = "@{}".format(escape_markdown(new_mem.username))
                    else:
                        username = mention

                    valid_format = escape_invalid_curly_brackets(
                        cust_welcome,
                        VALID_WELCOME_FORMATTERS,
                    )
                    res = valid_format.format(
                        first=escape_markdown(first_name),
                        last=escape_markdown(new_mem.last_name or first_name),
                        fullname=escape_markdown(fullname),
                        username=username,
                        mention=mention,
                        count=count,
                        chatname=escape_markdown(chat.title),
                        id=new_mem.id,
                    )

                else:
                    res = random.choice(sql.DEFAULT_WELCOME_MESSAGES).format(
                        first=escape_markdown(first_name),
                    )
                    keyb = []

                backup_message = random.choice(sql.DEFAULT_WELCOME_MESSAGES).format(
                    first=escape_markdown(first_name),
                )
                keyboard = InlineKeyboardMarkup(inline_keyboard=keyb)

        else:
            welcome_bool = False
            res = None
            keyboard = None
            backup_message = None
            reply = None

        if (
            await is_user_ban_protected(
                chat, new_mem.id, await client.get_chat_member(chat.id, new_mem.id)
            )
            or human_checks
        ):
            should_mute = False
        if new_mem.is_bot:
            should_mute = False

        captcha_enabled = False
        try:
            from Database.sql import captcha_sql

            captcha_enabled = await asyncio.to_thread(
                captcha_sql.is_captcha_enabled, chat.id
            )
        except Exception:
            LOGGER.exception("Could not check captcha status for chat %s", chat.id)

        if captcha_enabled:
            should_mute = False

        if user.id == new_mem.id:
            if should_mute:
                if welc_mutes == "soft":
                    await client.restrict_chat_member(
                        chat.id,
                        new_mem.id,
                        permissions=_mute_permissions(can_send_messages=True),
                        until_date=(int(time.time() + 24 * 60 * 60)),
                    )
                if welc_mutes == "strong":
                    welcome_bool = False
                    if not media_wel:
                        VERIFIED_USER_WAITLIST.update(
                            {
                                (chat.id, new_mem.id): {
                                    "should_welc": should_welc,
                                    "media_wel": False,
                                    "status": False,
                                    "update": message,
                                    "res": res,
                                    "keyboard": keyboard,
                                    "backup_message": backup_message,
                                },
                            },
                        )
                    else:
                        VERIFIED_USER_WAITLIST.update(
                            {
                                (chat.id, new_mem.id): {
                                    "should_welc": should_welc,
                                    "chat_id": chat.id,
                                    "status": False,
                                    "media_wel": True,
                                    "cust_content": cust_content,
                                    "welc_type": welc_type,
                                    "res": res,
                                    "keyboard": keyboard,
                                },
                            },
                        )
                    new_join_mem = '<a href="tg://user?id={}">{}</a>'.format(
                        user.id, html.escape(new_mem.first_name)
                    )
                    message = await msg.reply_text(
                        "{}\nYou have 120 seconds to verify you are human.".format(
                            new_join_mem
                        ),
                        reply_markup=InlineKeyboardMarkup(
                            inline_keyboard=[
                                [
                                    InlineKeyboardButton(
                                        text="I am human",
                                        callback_data="user_join_({})".format(
                                            new_mem.id
                                        ),
                                        style=ButtonStyle.SUCCESS,
                                    ),
                                ],
                            ],
                        ),
                        parse_mode=ParseMode.HTML,
                        # No explicit reply target: msg.reply_text() already replies
                        # to the message it was called on.
                    )
                    await client.restrict_chat_member(
                        chat.id,
                        new_mem.id,
                        permissions=_mute_permissions(),
                        # Telegram releases the mute even if the bot restarts
                        # before the in-memory 120 s verification job runs.
                        until_date=int(time.time()) + 130,
                    )
                    job_queue.run_once(
                        partial(check_not_bot, new_mem, chat.id, message.id),
                        120,
                        name="welcomemute",
                    )

        if welcome_bool:
            if media_wel:
                caption, format_opts = extract_format_fillings(res or "")
                caption, wants_rules = extract_rules_filling(caption)
                kb = keyboard
                if wants_rules:
                    btn = rules_button(chat.id)
                    rows = list(kb.inline_keyboard) if kb and kb.inline_keyboard else []
                    rows.append([btn])
                    kb = InlineKeyboardMarkup(inline_keyboard=rows)
                common = {
                    "caption": caption,
                    "reply_markup": kb,
                    "reply_parameters": (
                        ReplyParameters(message_id=reply) if reply else None
                    ),
                    "parse_mode": ParseMode.MARKDOWN,
                    "protect_content": format_opts["protect"],
                    "disable_notification": format_opts["nonotif"],
                }
                if welc_type in (sql.Types.PHOTO.value, sql.Types.VIDEO.value):
                    common["has_spoiler"] = format_opts["mediaspoiler"]
                sent = await ENUM_FUNC_MAP[welc_type](
                    chat.id,
                    cust_content,
                    **common,
                )
            else:
                sent = await send(message, res, keyboard, backup_message)
            if await asyncio.to_thread(sql.is_clean_welcome_enabled, chat.id):
                prev_welc = await asyncio.to_thread(sql.get_clean_pref, chat.id)
                if prev_welc:
                    try:
                        await client.delete_messages(chat.id, prev_welc)
                    except RPCError:
                        pass

                if sent:
                    await asyncio.to_thread(sql.set_clean_welcome, chat.id, sent.id)

        if welcome_log:
            return welcome_log

        if user.id == new_mem.id:
            welcome_log = (
                "{}\n#USER_JOINED\n<b>User</b>: {}\n<b>ID</b>: <code>{}</code>".format(
                    html.escape(chat.title),
                    mention_html(user.id, user.first_name),
                    user.id,
                )
            )
        elif new_mem.is_bot and user.id != new_mem.id:
            welcome_log = (
                "{}\n#BOT_ADDED\n<b>Bot</b>: {}\n<b>ID</b>: <code>{}</code>".format(
                    html.escape(chat.title),
                    mention_html(new_mem.id, new_mem.first_name),
                    new_mem.id,
                )
            )
        else:
            welcome_log = (
                "{}\n#USER_ADDED\n<b>User</b>: {}\n<b>ID</b>: <code>{}</code>".format(
                    html.escape(chat.title),
                    mention_html(new_mem.id, new_mem.first_name),
                    new_mem.id,
                )
            )
        return welcome_log

    return ""


async def check_not_bot(member, chat_id, message_id):
    member_dict = VERIFIED_USER_WAITLIST.pop((chat_id, member.id), None)
    if not member_dict:
        return
    member_status = member_dict.get("status")
    if not member_status:
        member_obj = None
        try:
            member_obj = await client.get_chat_member(chat_id, member.id)
        except Exception:
            LOGGER.exception(
                "Unable to check unverified user %s in chat %s", member.id, chat_id
            )
        if member_obj is not None and member_obj.status == ChatMemberStatus.BANNED:
            return
        try:
            await client.unban_chat_member(chat_id, member.id)
        except Exception:
            LOGGER.exception(
                "Unable to kick unverified user %s from chat %s", member.id, chat_id
            )

        try:
            await client.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text="User kicked. They can rejoin and try again.",
            )
        except Exception:
            LOGGER.exception(
                "Unable to update verification message %s in chat %s",
                message_id,
                chat_id,
            )


@on_message(filters.group & filters.left_chat_member, chained=True)
async def left_member(client, message: Message):
    chat = message.chat
    user = message.from_user
    should_goodbye, cust_goodbye, goodbye_type = await asyncio.to_thread(
        sql.get_gdbye_pref, chat.id
    )

    if not user or user.id == client.me.id:
        return

    if should_goodbye:
        cleanserv = await _should_clean(chat.id, message)
        if cleanserv:
            try:
                await client.delete_messages(chat.id, message.id)
            except RPCError:
                pass

        left_mem = message.left_chat_member
        if left_mem:
            if is_user_gbanned(left_mem.id):
                return

            if left_mem.id == client.me.id:
                return

            if left_mem.id == OWNER_ID:
                await message.reply_text(
                    "The owner left.",
                )
                return

            elif left_mem.id in DEV_USERS:
                await message.reply_text(
                    "Goodbye.",
                )
                return

            if goodbye_type != sql.Types.TEXT and goodbye_type != sql.Types.BUTTON_TEXT:
                await ENUM_FUNC_MAP[goodbye_type](chat.id, cust_goodbye)
                return

            first_name = left_mem.first_name or "PersonWithNoName"
            if cust_goodbye:
                if cust_goodbye == sql.DEFAULT_GOODBYE:
                    cust_goodbye = random.choice(sql.DEFAULT_GOODBYE_MESSAGES).format(
                        first=first_name,
                    )
                elif "%%%" in cust_goodbye:
                    cust_goodbye = random.choice(cust_goodbye.split("%%%"))
                if left_mem.last_name:
                    fullname = "{} {}".format(first_name, left_mem.last_name)
                else:
                    fullname = first_name
                count = await client.get_chat_members_count(chat.id)
                mention = mention_markdown(left_mem.id, first_name)
                if left_mem.username:
                    username = "@{}".format(left_mem.username)
                else:
                    username = mention

                valid_format = escape_invalid_curly_brackets(
                    cust_goodbye,
                    VALID_WELCOME_FORMATTERS,
                )
                res = valid_format.format(
                    first=first_name,
                    last=left_mem.last_name or first_name,
                    fullname=fullname,
                    username=username,
                    mention=mention,
                    count=count,
                    chatname=chat.title,
                    id=left_mem.id,
                )
                buttons = await asyncio.to_thread(sql.get_gdbye_buttons, chat.id)
                keyb = build_keyboard(buttons)

            else:
                res = random.choice(sql.DEFAULT_GOODBYE_MESSAGES).format(
                    first=first_name,
                )
                keyb = []

            keyboard = InlineKeyboardMarkup(inline_keyboard=keyb)

            await send(
                message,
                res,
                keyboard,
                random.choice(sql.DEFAULT_GOODBYE_MESSAGES).format(first=first_name),
            )


@on_message(filters.group & filters.command("welcome"), chained=True)
@check_admin(is_user=True)
async def welcome(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    if not args or args[0].lower() == "noformat":
        noformat = True
        pref, welcome_m, cust_content, welcome_type = await asyncio.to_thread(
            sql.get_welc_pref, chat.id
        )
        await message.reply_text(
            f"Welcome setting: `{pref}`.\n"
            f"The welcome message (with `{{}}` left unfilled):",
            parse_mode=ParseMode.MARKDOWN,
        )

        if welcome_type in (sql.Types.BUTTON_TEXT, sql.Types.TEXT):
            buttons = await asyncio.to_thread(sql.get_welc_buttons, chat.id)
            if noformat:
                welcome_m += revert_buttons(buttons)
                await message.reply_text(welcome_m)
            else:
                keyb = build_keyboard(buttons)
                keyboard = InlineKeyboardMarkup(inline_keyboard=keyb)
                await send(message, welcome_m, keyboard, sql.DEFAULT_WELCOME)
        else:
            buttons = await asyncio.to_thread(sql.get_welc_buttons, chat.id)
            if noformat:
                welcome_m += revert_buttons(buttons)
                await ENUM_FUNC_MAP[welcome_type](
                    chat.id, cust_content, caption=welcome_m
                )
            else:
                keyb = build_keyboard(buttons)
                keyboard = InlineKeyboardMarkup(inline_keyboard=keyb)
                caption, format_opts = extract_format_fillings(welcome_m or "")
                caption, wants_rules = extract_rules_filling(caption)
                if wants_rules:
                    rows = (
                        list(keyboard.inline_keyboard)
                        if keyboard.inline_keyboard
                        else []
                    )
                    rows.append([rules_button(chat.id)])
                    keyboard = InlineKeyboardMarkup(inline_keyboard=rows)
                send_kwargs = {
                    "caption": caption,
                    "reply_markup": keyboard,
                    "parse_mode": ParseMode.MARKDOWN,
                    "link_preview_options": LinkPreviewOptions(
                        is_disabled=not format_opts["preview"]
                    ),
                    "protect_content": format_opts["protect"],
                    "disable_notification": format_opts["nonotif"],
                }
                if welcome_type in (sql.Types.PHOTO.value, sql.Types.VIDEO.value):
                    send_kwargs["has_spoiler"] = format_opts["mediaspoiler"]
                await ENUM_FUNC_MAP[welcome_type](
                    chat.id,
                    cust_content,
                    **send_kwargs,
                )

    elif len(args) >= 1:
        if args[0].lower() in ("on", "yes"):
            await asyncio.to_thread(sql.set_welc_preference, str(chat.id), True)
            await message.reply_text(
                "Welcome messages enabled.",
            )

        elif args[0].lower() in ("off", "no"):
            await asyncio.to_thread(sql.set_welc_preference, str(chat.id), False)
            await message.reply_text(
                "Welcome messages disabled.",
            )

        else:
            await message.reply_text(
                "Use on/yes or off/no.",
            )


@on_message(filters.group & filters.command("goodbye"), chained=True)
@check_admin(is_user=True)
async def goodbye(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat

    if not args or args[0] == "noformat":
        noformat = True
        pref, goodbye_m, goodbye_type = await asyncio.to_thread(
            sql.get_gdbye_pref, chat.id
        )
        await message.reply_text(
            f"Goodbye setting: `{pref}`.\n"
            f"The goodbye message (with `{{}}` left unfilled):",
            parse_mode=ParseMode.MARKDOWN,
        )

        if goodbye_type in (sql.Types.BUTTON_TEXT, sql.Types.TEXT):
            buttons = await asyncio.to_thread(sql.get_gdbye_buttons, chat.id)
            if noformat:
                goodbye_m += revert_buttons(buttons)
                await message.reply_text(goodbye_m)
            else:
                keyb = build_keyboard(buttons)
                keyboard = InlineKeyboardMarkup(inline_keyboard=keyb)
                await send(message, goodbye_m, keyboard, sql.DEFAULT_GOODBYE)
        else:
            if noformat:
                await ENUM_FUNC_MAP[goodbye_type](chat.id, goodbye_m)
            else:
                await ENUM_FUNC_MAP[goodbye_type](
                    chat.id,
                    goodbye_m,
                    parse_mode=ParseMode.MARKDOWN,
                )

    elif len(args) >= 1:
        if args[0].lower() in ("on", "yes"):
            await asyncio.to_thread(sql.set_gdbye_preference, str(chat.id), True)
            await message.reply_text("Goodbye messages enabled.")

        elif args[0].lower() in ("off", "no"):
            await asyncio.to_thread(sql.set_gdbye_preference, str(chat.id), False)
            await message.reply_text("Goodbye messages disabled.")

        else:
            await message.reply_text(
                "Use on/yes or off/no.",
            )


@on_message(filters.group & filters.command("setwelcome"), chained=True)
@check_admin(is_user=True)
@loggable
async def set_welcome(client, message: Message):
    chat = message.chat
    user = message.from_user
    msg = message

    text, data_type, content, buttons = get_welcome_type(msg)

    if data_type is None:
        await msg.reply_text("Provide text or reply to a message.")
        return ""

    await asyncio.to_thread(
        sql.set_custom_welcome, chat.id, content, text, data_type, buttons
    )
    await msg.reply_text("Custom welcome message set.")

    return (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#SET_WELCOME\n"
        f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
        "Set the welcome message."
    )


@on_message(filters.group & filters.command("resetwelcome"), chained=True)
@check_admin(is_user=True)
@loggable
async def reset_welcome(client, message: Message):
    chat = message.chat
    user = message.from_user

    await asyncio.to_thread(
        sql.set_custom_welcome,
        chat.id,
        None,
        sql.DEFAULT_WELCOME,
        sql.Types.TEXT,
    )
    await message.reply_text("Welcome message reset to default.")

    return (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#RESET_WELCOME\n"
        f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
        "Reset the welcome message to default."
    )


@on_message(filters.group & filters.command("setgoodbye"), chained=True)
@check_admin(is_user=True)
@loggable
async def set_goodbye(client, message: Message):
    chat = message.chat
    user = message.from_user
    msg = message
    text, data_type, content, buttons = get_welcome_type(msg)

    if data_type is None:
        await msg.reply_text("Provide text or reply to a message.")
        return ""

    await asyncio.to_thread(
        sql.set_custom_gdbye, chat.id, content or text, data_type, buttons
    )
    await msg.reply_text("Custom goodbye message set.")
    return (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#SET_GOODBYE\n"
        f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
        "Set the goodbye message."
    )


@on_message(filters.group & filters.command("resetgoodbye"), chained=True)
@check_admin(is_user=True)
@loggable
async def reset_goodbye(client, message: Message) -> str:
    chat = message.chat
    user = message.from_user

    await asyncio.to_thread(
        sql.set_custom_gdbye, chat.id, sql.DEFAULT_GOODBYE, sql.Types.TEXT
    )
    await message.reply_text(
        "Goodbye message reset to default.",
    )

    return (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#RESET_GOODBYE\n"
        f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
        f"Reset the goodbye message."
    )


@on_message(filters.group & filters.command("welcomemute"), chained=True)
@check_admin(is_user=True)
@loggable
async def welcomemute(client, message: Message) -> str:
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user
    msg = message

    if len(args) >= 1:
        if args[0].lower() in ("off", "no"):
            await asyncio.to_thread(sql.set_welcome_mutes, chat.id, "off")
            await msg.reply_text("Welcome muting disabled.")
            return (
                f"<b>{html.escape(chat.title)}:</b>\n"
                f"#WELCOME_MUTE\n"
                f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
                f"Has toggled welcome mute to <b>off</b>."
            )
        elif args[0].lower() in ["soft"]:
            await asyncio.to_thread(sql.set_welcome_mutes, chat.id, "soft")
            await msg.reply_text(
                "New members cannot send media for 24 hours.",
            )
            return (
                f"<b>{html.escape(chat.title)}:</b>\n"
                f"#WELCOME_MUTE\n"
                f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
                f"Has toggled welcome mute to <b>soft</b>."
            )
        elif args[0].lower() in ["strong"]:
            await asyncio.to_thread(sql.set_welcome_mutes, chat.id, "strong")
            await msg.reply_text(
                "New members are muted until they verify. They have 120 seconds before being kicked.",
            )
            return (
                f"<b>{html.escape(chat.title)}:</b>\n"
                f"#WELCOME_MUTE\n"
                f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
                f"Has toggled welcome mute to <b>strong</b>."
            )
        else:
            await msg.reply_text(
                "Use <code>off</code>, <code>no</code>, <code>soft</code>, or <code>strong</code>.",
                parse_mode=ParseMode.HTML,
            )
            return ""
    else:
        curr_setting = await asyncio.to_thread(sql.welcome_mutes, chat.id)
        reply = (
            "Choose a setting: <code>off</code>, <code>no</code>, <code>soft</code>, or <code>strong</code>.\n"
            f"Current setting: <code>{curr_setting}</code>"
        )
        await msg.reply_text(reply, parse_mode=ParseMode.HTML)
        return ""


@on_message(filters.group & filters.command("cleanwelcome"), chained=True)
@check_admin(is_user=True)
@loggable
async def clean_welcome(client, message: Message) -> str:
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    user = message.from_user

    if not args:
        clean_pref = await asyncio.to_thread(sql.is_clean_welcome_enabled, chat.id)
        if clean_pref:
            await message.reply_text(
                "Old welcome messages are deleted.",
            )
        else:
            await message.reply_text(
                "Old welcome messages are not deleted.",
            )
        return ""

    if args[0].lower() in ("on", "yes"):
        await asyncio.to_thread(sql.set_clean_welcome_enabled, str(chat.id), True)
        await message.reply_text("Old welcome messages will be deleted.")
        return (
            f"<b>{html.escape(chat.title)}:</b>\n"
            f"#CLEAN_WELCOME\n"
            f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
            "Has toggled clean welcomes to <code>on</code>."
        )
    elif args[0].lower() in ("off", "no"):
        await asyncio.to_thread(sql.set_clean_welcome_enabled, str(chat.id), False)
        await message.reply_text("I won't delete old welcome messages.")
        return (
            f"<b>{html.escape(chat.title)}:</b>\n"
            f"#CLEAN_WELCOME\n"
            f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
            "Has toggled clean welcomes to <code>off</code>."
        )
    else:
        await message.reply_text(
            "Use on/yes or off/no.",
        )
        return ""


@check_admin(is_user=True)
async def _service_target(client, message: Message):
    """(chat_id, chat) for a service-cleaning command, honouring connections."""
    args = message.command[1:] if len(message.command) > 1 else []
    conn = await connected(
        client, message, message.chat, message.from_user.id, need_admin=True
    )
    if conn:
        chat = await client.get_chat(conn)
        return conn, chat, args
    if message.chat.type == ChatType.PRIVATE:
        await message.reply_text("This command is meant to be used in a group.")
        return None, None, args
    return message.chat.id, message.chat, args


@on_message(filters.group & filters.command("cleanservice"), chained=True)
@check_admin(permission="can_delete_messages", is_both=True)
@typing_action
async def cleanservice(client, message: Message) -> str:
    """Enable service-message cleaning, optionally for specific types only."""
    chat_id, chat, args = await _service_target(client, message)
    if chat_id is None:
        return ""

    if not args:
        await message.reply_text(
            "Clean service is <code>{}</code>. Types: <code>{}</code>".format(
                "on" if await asyncio.to_thread(sql.clean_service, chat_id) else "off",
                ", ".join(
                    sorted(await asyncio.to_thread(sql.get_service_types, chat_id))
                )
                or "all",
            ),
            parse_mode=ParseMode.HTML,
        )
        return ""

    first = args[0].lower()

    if first in ("on", "yes", "true", "1", "all"):
        await asyncio.to_thread(sql.set_clean_service, chat_id, True)
        # "all" means every type, so clear any narrower list.
        types = (
            set(SERVICE_TYPES)
            if first == "all"
            else await asyncio.to_thread(sql.get_service_types, chat_id)
        )
        await asyncio.to_thread(sql.set_service_types, chat_id, ",".join(sorted(types)))
        await message.reply_text(
            "Clean service is now <code>on</code> for: <code>{}</code>".format(
                ", ".join(sorted(types)) or "all"
            ),
            parse_mode=ParseMode.HTML,
        )
        return (
            f"<b>{html.escape(chat.title)}:</b>\n"
            f"#CLEANSERVICE\n"
            f"<b>Admin:</b> {mention_html(message.from_user.id, message.from_user.first_name)}\n"
            f"Clean service is now <b>on</b> for <code>{', '.join(sorted(types)) or 'all'}</code>."
        )

    if first in ("off", "no", "false", "0"):
        await asyncio.to_thread(sql.set_clean_service, chat_id, False)
        await asyncio.to_thread(sql.set_service_types, chat_id, "")
        await message.reply_text(
            "Clean service is now <code>off</code>.", parse_mode=ParseMode.HTML
        )
        return (
            f"<b>{html.escape(chat.title)}:</b>\n"
            f"#CLEANSERVICE\n"
            f"<b>Admin:</b> {mention_html(message.from_user.id, message.from_user.first_name)}\n"
            f"Clean service is now <b>off</b>."
        )

    wanted = {arg.lower() for arg in args}
    unknown = wanted - set(SERVICE_TYPES)
    if unknown:
        await message.reply_text(
            "Unknown service type(s): <code>{}</code>".format(
                ", ".join(sorted(unknown))
            ),
            parse_mode=ParseMode.HTML,
        )
        return ""

    await asyncio.to_thread(sql.set_clean_service, chat_id, True)
    merged = set(await asyncio.to_thread(sql.get_service_types, chat_id)) | wanted
    await asyncio.to_thread(sql.set_service_types, chat_id, ",".join(sorted(merged)))
    await message.reply_text(
        "Clean service is now <code>on</code> for: <code>{}</code>".format(
            ", ".join(sorted(merged))
        ),
        parse_mode=ParseMode.HTML,
    )
    return (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#CLEANSERVICE\n"
        f"<b>Admin:</b> {mention_html(message.from_user.id, message.from_user.first_name)}\n"
        f"Clean service is now <b>on</b> for <code>{', '.join(sorted(merged))}</code>."
    )


@on_message(filters.group & filters.command("nocleanservice"), chained=True)
@check_admin(permission="can_delete_messages", is_both=True)
@typing_action
async def nocleanservice(client, message: Message) -> str:
    """Stop deleting specific service types without clearing the rest."""
    chat_id, chat, args = await _service_target(client, message)
    if chat_id is None:
        return ""

    if not args:
        await message.reply_text(
            "Provide the service types to stop cleaning.",
            parse_mode=ParseMode.HTML,
        )
        return ""

    current = set(await asyncio.to_thread(sql.get_service_types, chat_id))
    removed = current & {arg.lower() for arg in args}
    if not removed:
        await message.reply_text(
            "Those types were not being cleaned.",
            parse_mode=ParseMode.HTML,
        )
        return ""

    current -= removed
    await asyncio.to_thread(sql.set_service_types, chat_id, ",".join(sorted(current)))
    await message.reply_text(
        "No longer cleaning: <code>{}</code>".format(", ".join(sorted(removed))),
        parse_mode=ParseMode.HTML,
    )
    return (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#CLEANSERVICE\n"
        f"<b>Admin:</b> {mention_html(message.from_user.id, message.from_user.first_name)}\n"
        f"No longer cleaning <code>{', '.join(sorted(removed))}</code>."
    )


@on_message(filters.group & filters.command("cleanservicetypes"), chained=True)
@check_admin(permission="can_delete_messages", is_both=True)
@typing_action
async def cleanservicetypes(client, message: Message) -> str:
    """List the service types this chat can clean."""
    await message.reply_text(
        "Service types you can use:\n"
        + "\n".join(
            f"\n <code>{name}</code>: {desc}"
            for name, desc in (
                ("all", "Every service message"),
                ("join", "When a new user joins, or is added"),
                ("leave", "When a user leaves, or is removed"),
                ("pin", "When a message is pinned"),
                ("photo", "When the chat photo changes"),
                ("title", "When the chat title changes"),
                ("videochat", "Video chat started, ended or scheduled"),
                ("other", "Payments, proximity alerts, webapps"),
            )
        ),
        parse_mode=ParseMode.HTML,
    )
    return ""


@on_callback(filters.regex(r"^user_join_\(-?\d+\)$"), chained=True)
async def user_button(client, query: CallbackQuery):
    match = re.fullmatch(r"user_join_\((-?\d+)\)", query.data)
    if not match:
        await query.answer("Invalid callback data.", show_alert=True)
        return
    try:
        join_user = int(match.group(1))
    except ValueError:
        await query.answer("Invalid callback data.", show_alert=True)
        return

    # The bot's own verification prompt is the message the query hangs off.
    message = query.message
    chat = message.chat
    user = query.from_user

    if join_user == user.id:
        await asyncio.to_thread(sql.set_human_checks, user.id, chat.id)
        waitlist_key = (chat.id, user.id)
        member_dict = VERIFIED_USER_WAITLIST.pop(waitlist_key, None)
        if not member_dict:
            return await query.answer(
                text="This verification has expired.", show_alert=True
            )
        member_dict["status"] = True
        VERIFIED_USER_WAITLIST[waitlist_key] = member_dict
        await query.answer(text="Verification complete. You are unmuted.")
        await client.restrict_chat_member(
            chat.id,
            user.id,
            permissions=ChatPermissions(
                can_send_messages=True,
                can_invite_users=True,
                can_pin_messages=True,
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
                can_manage_topics=False,
            ),
        )
        try:
            await client.delete_messages(chat.id, message.id)
        except RPCError:
            # Deleting needs rights and a message under 48h old; failure is
            # cosmetic, so it must not abort the greeting.
            LOGGER.debug(
                "Could not delete the join message in %s", chat.id, exc_info=True
            )
        if member_dict["should_welc"]:
            if member_dict["media_wel"]:
                caption, format_opts = extract_format_fillings(member_dict["res"] or "")
                caption, wants_rules = extract_rules_filling(caption)
                kb = member_dict["keyboard"]
                if wants_rules:
                    btn = rules_button(member_dict["chat_id"])
                    rows = list(kb.inline_keyboard) if kb and kb.inline_keyboard else []
                    rows.append([btn])
                    kb = InlineKeyboardMarkup(inline_keyboard=rows)
                common = {
                    "caption": caption,
                    "reply_markup": kb,
                    "parse_mode": ParseMode.MARKDOWN,
                    "protect_content": format_opts["protect"],
                    "disable_notification": format_opts["nonotif"],
                }
                if member_dict["welc_type"] in (
                    sql.Types.PHOTO.value,
                    sql.Types.VIDEO.value,
                ):
                    common["has_spoiler"] = format_opts["mediaspoiler"]
                sent = await ENUM_FUNC_MAP[member_dict["welc_type"]](
                    member_dict["chat_id"],
                    member_dict["cust_content"],
                    **common,
                )
            else:
                sent = await send(
                    member_dict["update"],
                    member_dict["res"],
                    member_dict["keyboard"],
                    member_dict["backup_message"],
                )

            if await asyncio.to_thread(sql.is_clean_welcome_enabled, chat.id):
                prev_welc = await asyncio.to_thread(sql.get_clean_pref, chat.id)
                if prev_welc:
                    try:
                        await client.delete_messages(chat.id, prev_welc)
                    except RPCError:
                        pass

                if sent:
                    await asyncio.to_thread(
                        sql.set_clean_welcome,
                        chat.id,
                        getattr(sent, "id", getattr(sent, "message_id", None)),
                    )

    else:
        await query.answer(text="You are not allowed to do this.")


WELC_MUTE_HELP_TXT = (
    "New members can be muted when they join to prevent spam. Options:\n"
    "• `/welcomemute soft`: Restrict new members from sending media for 24 hours.\n"
    "• `/welcomemute strong`: Mute new members until they verify they are human.\n"
    "• `/welcomemute off`: Disable welcome muting.\n"
    "Strong mode kicks a user who does not verify within 120 seconds. They can rejoin."
)


@on_message(filters.command("welcomehelp"), chained=True)
@check_admin(is_user=True)
async def welcome_help(client, message: Message):
    WELC_HELP_TXT = (
        "Welcome and goodbye messages can use variables. Each variable must be wrapped in `{}` to be replaced.\n"
        " • `{first}`: The user's first name.\n"
        " • `{last}`: The user's last name. Defaults to the first name.\n"
        " • `{fullname}`: The user's full name. Defaults to the first name.\n"
        " • `{username}`: The user's username. Defaults to a mention of the first name.\n"
        " • `{mention}`: A mention that tags the user with their first name.\n"
        " • `{id}`: The user's ID.\n"
        " • `{count}`: The user's member number.\n"
        " • `{chatname}`: The current chat name.\n"
        "Welcome messages support markdown for bold, italic, code, and links. Buttons are supported too.\n"
        "To add a rules button, use `[rules](buttonurl://t.me/"
        f"{BOT_USERNAME}?start=group_id)`. Replace `group_id` with the group ID from /id."
        " Group IDs start with a `-`, so keep the sign."
        " You can also set an image, GIF, video, or voice message as the welcome message by replying to it"
        " and using `/setwelcome`."
    )

    await message.reply_text(WELC_HELP_TXT, parse_mode=ParseMode.MARKDOWN)


@on_message(filters.command("welcomemutehelp"), chained=True)
@check_admin(is_user=True)
async def welcome_mute_help(client, message: Message):
    await message.reply_text(
        WELC_MUTE_HELP_TXT,
        parse_mode=ParseMode.MARKDOWN,
    )


def __migrate__(old_chat_id, new_chat_id):
    sql.migrate_chat(old_chat_id, new_chat_id)


def __chat_settings__(chat_id, user_id):
    welcome_pref = sql.get_welc_pref(chat_id)[0]
    goodbye_pref = sql.get_gdbye_pref(chat_id)[0]
    return (
        f"This chat has its welcome preference set to `{welcome_pref}`.\n"
        f"Its goodbye preference is `{goodbye_pref}`."
    )


__help__ = """
Admin only:
Default welcome:
/dwelcome on: Enable the default welcome template.
/dwelcome off: Disable the default welcome template.

Welcome and goodbye:
/welcome <on/off>: Enable or disable welcome messages.
/welcome: Show the current welcome settings.
/welcome noformat: Show the current welcome message without formatting.
/goodbye: Same arguments as /welcome.
/setwelcome <text>: Set a custom welcome message. Reply to media to use it.
/setgoodbye <text>: Set a custom goodbye message. Reply to media to use it.
/resetwelcome: Reset to the default welcome message.
/resetgoodbye: Reset to the default goodbye message.
/cleanwelcome <on/off>: Delete the previous welcome message when a member joins.
/welcomemutehelp: Show information about welcome mutes.
/cleanservice <on/off/types>: Delete Telegram service messages. Accepts on, off, all, or specific types.
/nocleanservice <types>: Stop deleting those service types.
/cleanservicetypes: List all supported service types.

Example:
A user joins, then leaves.

Welcome markdown:
/welcomehelp: Show more formatting information for custom messages.
"""

__mod_name__ = "Welcome"
__command_list__ = []
