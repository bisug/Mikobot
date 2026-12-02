from __future__ import annotations

import asyncio
import os
import re
import tempfile
from datetime import datetime
from html import escape
from random import choice

from pyrogram import filters
from pyrogram.enums import (
    ButtonStyle,
    ChatMemberStatus,
    ChatType,
    MessageEntityType,
    ParseMode,
    UserStatus,
)
from pyrogram.errors import RPCError
from pyrogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    User,
)

from Database.sql import warns_sql
from Database.sql.approve_sql import is_approved
from Mikobot import (
    ALIVE_IMG,
    BOT_NAME,
    DEMONS,
    DEV_USERS,
    DRAGONS,
    INFOPIC,
    OWNER_ID,
    TIGERS,
    WOLVES,
)
from Mikobot.events import on_message
from Mikobot.plugins.helper_funcs.chat_status import support_plus
from Mikobot.plugins.users import get_user_id
from Mikobot.utils.consts import ChatID
from Mikobot.utils.parser import mention_html

_UNAVAILABLE_TEXT = "Unable to get information for this user, channel, or group."

_ROLE_LABELS = (
    ("Owner", lambda uid: uid == OWNER_ID),
    ("Developer", lambda uid: uid in DEV_USERS),
    ("Dragon", lambda uid: uid in DRAGONS),
    ("Demon", lambda uid: uid in DEMONS),
    ("Tiger", lambda uid: uid in TIGERS),
    ("Wolf", lambda uid: uid in WOLVES),
)

_USER_STATUS_LABELS = {
    UserStatus.ONLINE: "🟢 Online",
    UserStatus.OFFLINE: "⚫ Offline",
    UserStatus.RECENTLY: "🟡 Recently",
    UserStatus.LAST_WEEK: "🟠 Within a week",
    UserStatus.LAST_MONTH: "🔴 Within a month",
    UserStatus.LONG_AGO: "⚪ Long time ago",
}

_MEMBER_STATUS_LABELS = {
    ChatMemberStatus.OWNER: "👑 Owner",
    ChatMemberStatus.ADMINISTRATOR: "🛡️ Administrator",
    ChatMemberStatus.MEMBER: "👤 Member",
    ChatMemberStatus.RESTRICTED: "🔇 Restricted",
    ChatMemberStatus.LEFT: "🚪 Left",
    ChatMemberStatus.BANNED: "🚫 Banned",
}

_PRIVILEGE_LABELS = (
    ("is_anonymous", "Anonymous"),
    ("can_manage_chat", "Manage Chat"),
    ("can_delete_messages", "Delete Messages"),
    ("can_manage_video_chats", "Video Chats"),
    ("can_restrict_members", "Ban/Mute"),
    ("can_promote_members", "Promote Admins"),
    ("can_change_info", "Change Info"),
    ("can_invite_users", "Invite Users"),
    ("can_pin_messages", "Pin Messages"),
    ("can_manage_topics", "Manage Topics"),
)


def _opt_str(obj, attr: str) -> str | None:
    val = getattr(obj, attr, None)
    return val if isinstance(val, str) and val else None


def _opt_int(obj, attr: str) -> int | None:
    val = getattr(obj, attr, None)
    return val if isinstance(val, int) and not isinstance(val, bool) else None


def _opt_bool(obj, attr: str) -> bool | None:
    val = getattr(obj, attr, None)
    return val if isinstance(val, bool) else None


def _opt_dt(obj, attr: str) -> datetime | None:
    val = getattr(obj, attr, None)
    return val if isinstance(val, datetime) else None


def _first_attr(attr_fn, *objs):
    for obj in objs:
        if obj is not None:
            val = attr_fn(obj)
            if val is not None:
                return val
    return None


def _format_tg_time(dt: datetime | None, fmt: str = "dt") -> str | None:
    if not isinstance(dt, datetime):
        return None
    ts = int(dt.timestamp())
    fallback = dt.strftime("%Y-%m-%d %H:%M UTC")
    return f'<tg-time unix="{ts}" format="{fmt}">{fallback}</tg-time>'


def _format_duration(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def _rich_quote(text: str) -> str:
    """Format multi-line or descriptive text as a rich Telegram blockquote."""
    tag = (
        "blockquote expandable"
        if (len(text) > 200 or text.count("\n") >= 4)
        else "blockquote"
    )
    return f"<{tag}>{escape(text)}</{tag}>"


def _plain_len(html_text: str) -> int:
    return len(re.sub(r"<[^>]+>", "", html_text))


def _collect_usernames(primary: str | None, *objs) -> list[str]:
    extras: list[str] = []
    for obj in objs:
        raw_list = getattr(obj, "usernames", None)
        if not isinstance(raw_list, (list, tuple)):
            continue
        for item in raw_list:
            uname = _opt_str(item, "username")
            if uname and uname != primary and uname not in extras:
                extras.append(uname)
    return extras


def _collect_badges(*objs) -> list[str]:
    badges: list[str] = []
    seen: set[str] = set()

    def add(badge: str) -> None:
        if badge not in seen:
            seen.add(badge)
            badges.append(badge)

    for obj in objs:
        if obj is None:
            continue
        vs = getattr(obj, "verification_status", None)
        if _opt_bool(vs, "is_verified") or _opt_bool(obj, "is_verified"):
            add("✅ Verified")
        if _opt_bool(vs, "is_scam") or _opt_bool(obj, "is_scam"):
            add("🚨 Scam")
        if _opt_bool(vs, "is_fake") or _opt_bool(obj, "is_fake"):
            add("⚠️ Fake")
        if _opt_bool(obj, "is_support"):
            add("🛟 Official Support")
        if _opt_bool(obj, "is_deleted"):
            add("💀 Deleted Account")
        if _opt_bool(obj, "is_restricted"):
            add("⛔ Restricted")
        if _opt_bool(obj, "is_bot"):
            add("🤖 Bot")
    return badges


def _format_restrictions(*objs) -> list[str]:
    items: list[str] = []
    for obj in objs:
        restrictions = getattr(obj, "restrictions", None)
        if not isinstance(restrictions, (list, tuple)):
            continue
        for entry in restrictions:
            reason = _opt_str(entry, "reason")
            platform = _opt_str(entry, "platform")
            if reason or platform:
                label = f"[{platform}] " if platform else ""
                items.append(f"{label}{reason or 'Restricted'}")
        if items:
            break
    return items


def _format_birthday(birthday) -> str | None:
    day = _opt_int(birthday, "day")
    month = _opt_int(birthday, "month")
    if day is None or month is None:
        return None
    year = _opt_int(birthday, "year")
    if year:
        return f"{day:02d}/{month:02d}/{year}"
    return f"{day:02d}/{month:02d}"


def _format_channel_ref(channel) -> str | None:
    if channel is None:
        return None
    title = _opt_str(channel, "title")
    uname = _opt_str(channel, "username")
    cid = _opt_int(channel, "id")
    if not (title or uname or cid):
        return None
    label = escape(title or (f"@{uname}" if uname else str(cid)))
    if uname:
        return f'<a href="https://t.me/{escape(uname)}">{label}</a>'
    if cid:
        return f"{label} (<code>{cid}</code>)"
    return label


def _extract_sender_id(
    target_msg: Message, fallback_chat: Message
) -> tuple[int | None, bool]:
    if getattr(target_msg, "sender_chat", None) and _opt_int(
        target_msg.sender_chat, "id"
    ):
        return target_msg.sender_chat.id, False
    from_user = getattr(target_msg, "from_user", None)
    if from_user and _opt_int(from_user, "id"):
        if from_user.id == ChatID.FAKE_CHANNEL:
            if getattr(target_msg, "sender_chat", None):
                return target_msg.sender_chat.id, False
            return fallback_chat.chat.id, False
        return from_user.id, bool(_opt_bool(from_user, "is_premium"))
    return None, False


async def _resolve_target(
    client, message: Message, args: list[str]
) -> tuple[int | None, bool]:
    if args:
        arg = args[0].strip()
        if arg.lstrip("-").isdigit():
            return int(arg), False

        for ent in getattr(message, "entities", None) or []:
            if (
                ent.type == MessageEntityType.TEXT_MENTION
                and getattr(ent, "user", None)
                and _opt_int(ent.user, "id")
            ):
                return ent.user.id, bool(_opt_bool(ent.user, "is_premium"))

        lookup = arg
        if lookup.startswith(("https://t.me/", "http://t.me/", "t.me/")):
            lookup = "@" + lookup.split("t.me/", 1)[1].split("/", 1)[0].split("?", 1)[0]
        elif not lookup.startswith("@"):
            lookup = f"@{lookup}"

        user_id = await get_user_id(lookup)
        if user_id:
            return user_id, False
        try:
            chat_obj = await client.get_chat(lookup)
            return chat_obj.id, False
        except RPCError, Exception:
            return None, False

    if message.reply_to_message and not getattr(
        message.reply_to_message, "forum_topic_created", None
    ):
        return _extract_sender_id(message.reply_to_message, message)

    return _extract_sender_id(message, message)


def _extract_member_privileges(privileges) -> str:
    if privileges is None:
        return ""
    enabled = [
        label
        for attr, label in _PRIVILEGE_LABELS
        if _opt_bool(privileges, attr) is True
    ]
    return ", ".join(enabled)


def _format_user_reference(user_obj) -> str | None:
    if not isinstance(user_obj, User) and _opt_int(user_obj, "id") is None:
        return None
    uid = _opt_int(user_obj, "id")
    if uid is None:
        return None
    name = _opt_str(user_obj, "first_name") or str(uid)
    return mention_html(uid, name)


async def _build_user_section(
    client, chat: Message, chat_obj, user_obj, premium_hint: bool
) -> str:
    uid = chat_obj.id
    username = _first_attr(lambda o: _opt_str(o, "username"), chat_obj, user_obj)
    is_bot = bool(
        _opt_bool(user_obj, "is_bot")
        or getattr(chat_obj, "type", None) == ChatType.BOT
        or (username and username.lower().endswith("bot"))
    )

    lines = [
        "<b><u>🤖 Bot Information</u></b>"
        if is_bot
        else "<b><u>👤 User Information</u></b>",
        "",
        f"<b>ID:</b> <code>{uid}</code>",
    ]

    first_name = _first_attr(lambda o: _opt_str(o, "first_name"), chat_obj, user_obj)
    if first_name:
        lines.append(f"<b>First Name:</b> {escape(first_name)}")
    last_name = _first_attr(lambda o: _opt_str(o, "last_name"), chat_obj, user_obj)
    if last_name:
        lines.append(f"<b>Last Name:</b> {escape(last_name)}")
    if username:
        lines.append(f"<b>Username:</b> @{escape(username)}")

    extra_usernames = _collect_usernames(username, chat_obj, user_obj)
    if extra_usernames:
        formatted = ", ".join(f"<code>@{escape(u)}</code>" for u in extra_usernames)
        lines.append(f"<b>Collectible Usernames:</b> {formatted}")

    lines.append(f"<b>Permalink:</b> {mention_html(uid, 'link')}")

    dc_id = _first_attr(lambda o: _opt_int(o, "dc_id"), user_obj, chat_obj)
    if dc_id is not None:
        lines.append(f"<b>DC ID:</b> <code>DC-{dc_id}</code>")

    lang = _opt_str(user_obj, "language_code")
    if lang:
        lines.append(f"<b>Language:</b> <code>{escape(lang)}</code>")

    premium = _opt_bool(user_obj, "is_premium")
    if premium is None:
        premium = premium_hint

    profile_lines: list[str] = []
    if not is_bot:
        profile_lines.append(f"<b>Premium User:</b> {'Yes' if premium else 'No'}")

    status_val = getattr(user_obj, "status", None)
    if isinstance(status_val, UserStatus):
        status_text = _USER_STATUS_LABELS.get(status_val, status_val.name.title())
        last_seen = _format_tg_time(_opt_dt(user_obj, "last_online_date"))
        if status_val == UserStatus.OFFLINE and last_seen:
            status_text = f"{status_text} ({last_seen})"
        profile_lines.append(f"<b>Last Seen:</b> {status_text}")

    badges = _collect_badges(user_obj, chat_obj)
    if badges:
        profile_lines.append(f"<b>Flags:</b> <i>{', '.join(badges)}</i>")

    bot_verif = getattr(chat_obj, "bot_verification", None) or getattr(
        user_obj, "bot_verification", None
    )
    bot_verif_desc = _opt_str(bot_verif, "custom_description")
    if bot_verif_desc:
        profile_lines.append(
            f"<b>Bot Verification:</b> <i>{escape(bot_verif_desc)}</i>"
        )

    birthday = _format_birthday(
        getattr(chat_obj, "birthday", None) or getattr(user_obj, "birthday", None)
    )
    if birthday:
        profile_lines.append(f"<b>Birthday:</b> <code>{birthday}</code>")

    personal_channel = _format_channel_ref(
        getattr(chat_obj, "personal_channel", None)
        or getattr(user_obj, "personal_channel", None)
    )
    if personal_channel:
        profile_lines.append(f"<b>Personal Channel:</b> {personal_channel}")

    common_chats = _first_attr(
        lambda o: _opt_int(o, "common_chats"), user_obj, chat_obj
    )
    if common_chats is not None:
        profile_lines.append(f"<b>Common Chats:</b> <code>{common_chats}</code>")

    gift_count = _first_attr(lambda o: _opt_int(o, "gift_count"), chat_obj, user_obj)
    if gift_count:
        profile_lines.append(f"<b>Gifts Received:</b> <code>{gift_count}</code>")

    rating = getattr(chat_obj, "rating", None) or getattr(user_obj, "rating", None)
    rating_level = _opt_int(rating, "level")
    if rating_level is not None:
        profile_lines.append(f"<b>Stars Rating Level:</b> <code>{rating_level}</code>")

    if is_bot:
        bot_caps = []
        if _opt_bool(user_obj, "can_join_groups") is not None:
            bot_caps.append(f"Groups: {'Yes' if user_obj.can_join_groups else 'No'}")
        if _opt_bool(user_obj, "can_read_all_group_messages") is not None:
            privacy = "Off" if user_obj.can_read_all_group_messages else "On"
            bot_caps.append(f"Privacy: {privacy}")
        if _opt_bool(user_obj, "inline_need_location"):
            bot_caps.append("Inline Location")
        if _opt_bool(user_obj, "has_main_web_app"):
            bot_caps.append("Web App")
        if _opt_bool(user_obj, "has_topics"):
            bot_caps.append("Topics")
        active_users = _opt_int(user_obj, "active_users_count")
        if active_users is not None:
            bot_caps.append(f"MAU: {active_users:,}")
        if bot_caps:
            profile_lines.append(f"<b>Capabilities:</b> <i>{', '.join(bot_caps)}</i>")

    restrictions = _format_restrictions(user_obj, chat_obj)
    if restrictions:
        joined = escape("; ".join(restrictions))
        profile_lines.append(f"<b>Restrictions:</b> <tg-spoiler>{joined}</tg-spoiler>")

    if profile_lines:
        lines.append("")
        lines.extend(profile_lines)

    bio = _first_attr(lambda o: _opt_str(o, "bio"), chat_obj, user_obj)
    if bio:
        lines.append("")
        lines.append(f"<b>📝 Bio:</b>\n{_rich_quote(bio)}")

    if chat.type in (ChatType.GROUP, ChatType.SUPERGROUP, ChatType.FORUM):
        group_lines: list[str] = []
        try:
            chat_member = await client.get_chat_member(chat.id, uid)
            status = getattr(chat_member, "status", None)
            if isinstance(status, ChatMemberStatus):
                status_str = _MEMBER_STATUS_LABELS.get(status, str(status))
            else:
                status_str = str(status)
            group_lines.append(f"<b>Presence:</b> {status_str}")

            custom_title = _opt_str(chat_member, "custom_title") or _opt_str(
                chat_member, "tag"
            )
            if custom_title:
                group_lines.append(f"➲ <b>Admin Title:</b> {escape(custom_title)}")

            joined = _format_tg_time(_opt_dt(chat_member, "joined_date"))
            if joined:
                group_lines.append(f"➲ <b>Joined:</b> {joined}")

            until = _format_tg_time(_opt_dt(chat_member, "until_date"))
            if until:
                group_lines.append(f"➲ <b>Until:</b> {until}")

            invited_by = _format_user_reference(
                getattr(chat_member, "invited_by", None)
            )
            if invited_by:
                group_lines.append(f"➲ <b>Invited By:</b> {invited_by}")

            promoted_by = _format_user_reference(
                getattr(chat_member, "promoted_by", None)
            )
            if promoted_by:
                group_lines.append(f"➲ <b>Promoted By:</b> {promoted_by}")

            privs = _extract_member_privileges(getattr(chat_member, "privileges", None))
            if privs:
                group_lines.append(f"➲ <b>Admin Rights:</b> <i>{privs}</i>")
        except RPCError, ValueError:
            pass

        if is_approved(chat.id, uid):
            group_lines.append("➲ <b>Approved:</b> This user is approved in this chat.")

        try:
            warn_data = await asyncio.to_thread(warns_sql.get_warns, uid, chat.id)
            if warn_data and warn_data[0]:
                num_warns, reasons = warn_data
                limit, _ = await asyncio.to_thread(warns_sql.get_warn_setting, chat.id)
                group_lines.append(
                    f"➲ <b>Warnings:</b> <code>{num_warns}/{limit}</code>"
                )
                if reasons:
                    reason_text = "\n".join(f"• {r}" for r in reasons[:5])
                    group_lines.append(_rich_quote(reason_text))
        except Exception:
            pass

        if group_lines:
            lines.append("")
            lines.append("<b><u>👥 Group Membership</u></b>")
            lines.extend(group_lines)

    for role_name, matcher in _ROLE_LABELS:
        if matcher(uid):
            lines.append("")
            lines.append(f"<b>🎖️ Role:</b> <u>{role_name}</u>")
            break

    from Mikobot.__main__ import USER_INFO

    module_blocks: list[str] = []
    for mod in USER_INFO:
        try:
            mod_info = mod.__user_info__(uid).strip()
        except TypeError:
            mod_info = mod.__user_info__(uid, chat.id).strip()
        if mod_info:
            module_blocks.append(mod_info)

    if module_blocks:
        lines.append("")
        lines.extend(module_blocks)

    return "\n".join(lines)


def _build_chat_section(chat_obj) -> str:
    ctype = getattr(chat_obj, "type", None)
    if ctype == ChatType.CHANNEL:
        header = "<b><u>📢 Channel Information</u></b>"
        type_label = "Channel"
    elif ctype == ChatType.FORUM or _opt_bool(chat_obj, "is_forum"):
        header = "<b><u>🧵 Forum Information</u></b>"
        type_label = "Forum Supergroup"
    elif ctype == ChatType.SUPERGROUP:
        header = "<b><u>👥 Supergroup Information</u></b>"
        type_label = "Supergroup"
    else:
        header = "<b><u>👥 Group Information</u></b>"
        type_label = "Group"

    lines = [
        header,
        "",
        f"<b>ID:</b> <code>{chat_obj.id}</code>",
        f"<b>Type:</b> <i>{type_label}</i>",
    ]

    title = _opt_str(chat_obj, "title")
    if title:
        lines.append(f"<b>Title:</b> {escape(title)}")

    username = _opt_str(chat_obj, "username")
    if username:
        lines.append(f"<b>Username:</b> @{escape(username)}")

    extra_usernames = _collect_usernames(username, chat_obj)
    if extra_usernames:
        formatted = ", ".join(f"<code>@{escape(u)}</code>" for u in extra_usernames)
        lines.append(f"<b>Collectible Usernames:</b> {formatted}")

    if username:
        lines.append(
            f'<b>Permalink:</b> <a href="https://t.me/{escape(username)}">link</a>'
        )
    else:
        lines.append(f"<b>Permalink:</b> {mention_html(chat_obj.id, 'link')}")

    dc_id = _opt_int(chat_obj, "dc_id")
    if dc_id is not None:
        lines.append(f"<b>DC ID:</b> <code>DC-{dc_id}</code>")

    stats_lines: list[str] = []
    members_count = _opt_int(chat_obj, "members_count")
    if members_count is not None:
        stats_lines.append(f"<b>Members:</b> <code>{members_count:,}</code>")
    online_count = _opt_int(chat_obj, "online_count")
    if online_count is not None:
        stats_lines.append(f"<b>Online:</b> <code>{online_count:,}</code>")
    admins_count = _opt_int(chat_obj, "admins_count")
    if admins_count is not None:
        stats_lines.append(f"<b>Admins:</b> <code>{admins_count:,}</code>")
    banned_count = _opt_int(chat_obj, "banned_count")
    if banned_count is not None:
        stats_lines.append(f"<b>Banned:</b> <code>{banned_count:,}</code>")
    level = _opt_int(chat_obj, "level")
    boosts = _opt_int(chat_obj, "boosts_applied")
    if level is not None or boosts is not None:
        boost_str = f"Level <code>{level or 0}</code>"
        if boosts is not None:
            boost_str += f" (<code>{boosts}</code> boosts)"
        stats_lines.append(f"<b>Boosts:</b> {boost_str}")

    if stats_lines:
        lines.append("")
        lines.extend(stats_lines)

    settings_lines: list[str] = []
    badges = _collect_badges(chat_obj)
    if badges:
        settings_lines.append(f"<b>Flags:</b> <i>{', '.join(badges)}</i>")

    flags = [
        label
        for attr, label in (
            ("is_public", "Public"),
            ("join_by_request", "Join by Request"),
            ("has_visible_history", "Visible History"),
            ("has_protected_content", "Protected Content"),
            ("has_aggressive_anti_spam_enabled", "Aggressive Anti-Spam"),
            ("has_automatic_translation", "Auto-Translate"),
        )
        if _opt_bool(chat_obj, attr) is True
    ]
    if flags:
        settings_lines.append(f"<b>Settings:</b> <i>{', '.join(flags)}</i>")

    slow_mode = _opt_int(chat_obj, "slow_mode_delay")
    if slow_mode:
        settings_lines.append(
            f"<b>Slow Mode:</b> <code>{_format_duration(slow_mode)}</code>"
        )

    auto_delete = _opt_int(chat_obj, "message_auto_delete_time")
    if auto_delete:
        settings_lines.append(
            f"<b>Auto-Delete:</b> <code>{_format_duration(auto_delete)}</code>"
        )

    linked_ref = _format_channel_ref(getattr(chat_obj, "linked_chat", None))
    linked_id = _opt_int(chat_obj, "linked_chat_id")
    if linked_ref:
        settings_lines.append(f"<b>Linked Chat:</b> {linked_ref}")
    elif linked_id is not None:
        settings_lines.append(f"<b>Linked Chat ID:</b> <code>{linked_id}</code>")

    sticker_set = _opt_str(chat_obj, "sticker_set_name")
    if sticker_set:
        esc = escape(sticker_set)
        settings_lines.append(
            f'<b>Sticker Set:</b> <a href="https://t.me/addstickers/{esc}">{esc}</a>'
        )
    emoji_set = _opt_str(chat_obj, "custom_emoji_sticker_set_name")
    if emoji_set:
        esc = escape(emoji_set)
        settings_lines.append(
            f'<b>Emoji Set:</b> <a href="https://t.me/addemoji/{esc}">{esc}</a>'
        )

    restrictions = _format_restrictions(chat_obj)
    if restrictions:
        joined = escape("; ".join(restrictions))
        settings_lines.append(f"<b>Restrictions:</b> <tg-spoiler>{joined}</tg-spoiler>")

    if settings_lines:
        lines.append("")
        lines.extend(settings_lines)

    description = _opt_str(chat_obj, "description")
    if description:
        lines.append("")
        lines.append(f"<b>📝 Description:</b>\n{_rich_quote(description)}")

    return "\n".join(lines)


def _build_buttons(chat_obj, user_obj) -> InlineKeyboardMarkup | None:
    row: list[InlineKeyboardButton] = []
    username = _first_attr(lambda o: _opt_str(o, "username"), chat_obj, user_obj)
    if username:
        is_user = getattr(chat_obj, "type", None) in (ChatType.PRIVATE, ChatType.BOT)
        row.append(
            InlineKeyboardButton(
                text="👤 Open Profile" if is_user else "🔗 Open Chat",
                url=f"https://t.me/{username}",
                style=ButtonStyle.PRIMARY,
            )
        )

    personal_channel = getattr(chat_obj, "personal_channel", None) or getattr(
        user_obj, "personal_channel", None
    )
    pc_username = _opt_str(personal_channel, "username")
    if pc_username and pc_username != username:
        row.append(
            InlineKeyboardButton(
                text="📢 Personal Channel",
                url=f"https://t.me/{pc_username}",
                style=ButtonStyle.SUCCESS,
            )
        )

    linked_chat = getattr(chat_obj, "linked_chat", None)
    lc_username = _opt_str(linked_chat, "username")
    if lc_username and lc_username != username:
        row.append(
            InlineKeyboardButton(
                text="💬 Linked Chat",
                url=f"https://t.me/{lc_username}",
                style=ButtonStyle.SUCCESS,
            )
        )

    return InlineKeyboardMarkup([row]) if row else None


@on_message(filters.command(["info", "book"]), chained=True)
async def info(client, message: Message):
    chat = message.chat
    args = message.command[1:] if len(message.command) > 1 else []

    def reply_with_text(text, reply_markup=None):
        kwargs = {
            "parse_mode": ParseMode.HTML,
            "link_preview_options": LinkPreviewOptions(is_disabled=True),
        }
        if reply_markup is not None:
            kwargs["reply_markup"] = reply_markup
        return message.reply_text(text, **kwargs)

    reply = await message.reply_text(
        "<code>Getting information...</code>", parse_mode=ParseMode.HTML
    )

    userid, premium = await _resolve_target(client, message, args)
    if not userid:
        await reply_with_text(_UNAVAILABLE_TEXT)
        return

    try:
        chat_obj = await client.get_chat(userid)
    except RPCError, Exception:
        await reply_with_text(_UNAVAILABLE_TEXT)
        return

    user_obj = None
    is_user_target = getattr(chat_obj, "type", None) in (
        ChatType.PRIVATE,
        ChatType.BOT,
    )
    if is_user_target and hasattr(client, "get_users"):
        try:
            candidate = await client.get_users(chat_obj.id)
            if _opt_int(candidate, "id") == chat_obj.id:
                user_obj = candidate
        except RPCError, Exception:
            pass

    if is_user_target:
        head = await _build_user_section(client, chat, chat_obj, user_obj, premium)
    else:
        head = _build_chat_section(chat_obj)

    reply_markup = _build_buttons(chat_obj, user_obj)
    photo = getattr(chat_obj, "photo", None)

    if INFOPIC and photo and _plain_len(head) <= 1024:
        try:
            with tempfile.TemporaryDirectory(prefix="yae-info-") as tempdir:
                photo_path = os.path.join(tempdir, f"{chat_obj.id}.png")
                await client.download_media(photo, file_name=photo_path)
                await message.reply_photo(
                    photo=photo_path,
                    caption=head,
                    parse_mode=ParseMode.HTML,
                    reply_markup=reply_markup,
                )
                try:
                    await reply.delete()
                except RPCError, Exception:
                    pass
                return
        except RPCError, OSError, Exception:
            pass

    try:
        await reply.delete()
    except RPCError, Exception:
        pass

    try:
        await reply_with_text(head, reply_markup=reply_markup)
    except RPCError:
        await reply_with_text(escape(head))


@support_plus
@on_message(filters.command(["stats", "gstats"]), chained=True)
async def stats(client, message: Message):
    from Mikobot.__main__ import STATS

    stats_text = f"<b>{escape(BOT_NAME)}'s Statistics:</b>\n\n" + "\n".join(
        [mod.__stats__() for mod in STATS]
    )
    result = re.sub(r"(\d+)", r"<code>\1</code>", stats_text)

    keyboard = [
        [
            InlineKeyboardButton(
                text="Infamous Hydra",
                url="https://t.me/Infamous_Hydra",
                style=ButtonStyle.PRIMARY,
            ),
        ]
    ]

    reply_markup = InlineKeyboardMarkup(inline_keyboard=keyboard)

    await message.reply_photo(
        photo=str(choice(ALIVE_IMG)),
        caption=result,
        parse_mode=ParseMode.HTML,
        reply_markup=reply_markup,
    )


__help__ = """
Commands:
/info: Fetch user, bot, group, or channel information.
/uinfo: Fetch user information in a banner.
"""


__mod_name__ = "Info"
__command_list__ = ["info"]
