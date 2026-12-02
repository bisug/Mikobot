from __future__ import annotations

import asyncio
import html
import os
import re
import tempfile
from datetime import UTC, datetime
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
    CopyTextButton,
    EphemeralMessageParameters,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputRichBlockBlockQuotation,
    InputRichBlockButtons,
    InputRichBlockDetails,
    InputRichBlockDivider,
    InputRichBlockExpandableBlockQuotation,
    InputRichBlockFooter,
    InputRichBlockList,
    InputRichBlockListItem,
    InputRichBlockParagraph,
    InputRichBlockPhoto,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    LinkPreviewOptions,
    Message,
    ReplyParameters,
    RichBlockCaption,
    RichBlockTableCell,
    RichMessageButton,
    RichTextBold,
    RichTextCode,
    RichTextDateTime,
    RichTextItalic,
    RichTextSpoiler,
    RichTextTextMention,
    RichTextUnderline,
    RichTextUrl,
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


def _rich_quote_html(text: str) -> str:
    """Format descriptive text as a rich HTML blockquote."""
    tag = (
        "blockquote expandable"
        if (len(text) > 200 or text.count("\n") >= 4)
        else "blockquote"
    )
    return f"<{tag}>{escape(text)}</{tag}>"


def _rich_quote_block(text: str, label: str):
    """Build a rich message block quotation (expandable when long)."""
    if len(text) > 200 or text.count("\n") >= 4:
        return InputRichBlockExpandableBlockQuotation(
            text=text,
            credit=RichTextItalic(f"{label} (tap to expand)"),
        )
    return InputRichBlockBlockQuotation(
        blocks=[InputRichBlockParagraph(text=text)],
        credit=RichTextItalic(label),
    )


def _table_row(label: str, value) -> list[RichBlockTableCell]:
    return [
        RichBlockTableCell(text=RichTextBold(label), is_header=True, align="left"),
        RichBlockTableCell(text=value, align="left"),
    ]


def _plain_len(html_text: str) -> int:
    return len(re.sub(r"<[^>]+>", "", html_text))


def _strip_html(raw_html: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", raw_html)).strip()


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


def _format_channel_parts(channel) -> tuple[str, str | None, int | None] | None:
    if channel is None:
        return None
    title = _opt_str(channel, "title")
    uname = _opt_str(channel, "username")
    cid = _opt_int(channel, "id")
    if not (title or uname or cid):
        return None
    label = title or (f"@{uname}" if uname else str(cid))
    return label, uname, cid


def _format_channel_html(channel) -> str | None:
    parts = _format_channel_parts(channel)
    if not parts:
        return None
    label, uname, cid = parts
    esc_label = escape(label)
    if uname:
        return f'<a href="https://t.me/{escape(uname)}">{esc_label}</a>'
    if cid:
        return f"{esc_label} (<code>{cid}</code>)"
    return esc_label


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


def _extract_member_privileges(privileges) -> list[str]:
    if privileges is None:
        return []
    return [
        label
        for attr, label in _PRIVILEGE_LABELS
        if _opt_bool(privileges, attr) is True
    ]


def _format_user_reference_html(user_obj) -> str | None:
    uid = _opt_int(user_obj, "id")
    if uid is None:
        return None
    name = _opt_str(user_obj, "first_name") or str(uid)
    return mention_html(uid, name)


def _collect_user_data(chat_obj, user_obj, premium_hint: bool) -> dict:
    uid = chat_obj.id
    username = _first_attr(lambda o: _opt_str(o, "username"), chat_obj, user_obj)
    is_bot = bool(
        _opt_bool(user_obj, "is_bot")
        or getattr(chat_obj, "type", None) == ChatType.BOT
        or (username and username.lower().endswith("bot"))
    )
    first_name = _first_attr(lambda o: _opt_str(o, "first_name"), chat_obj, user_obj)
    last_name = _first_attr(lambda o: _opt_str(o, "last_name"), chat_obj, user_obj)
    extra_usernames = _collect_usernames(username, chat_obj, user_obj)
    dc_id = _first_attr(lambda o: _opt_int(o, "dc_id"), user_obj, chat_obj)
    lang = _opt_str(user_obj, "language_code")
    premium = _opt_bool(user_obj, "is_premium")
    if premium is None:
        premium = premium_hint

    status_val = getattr(user_obj, "status", None)
    last_seen_dt = _opt_dt(user_obj, "last_online_date")
    badges = _collect_badges(user_obj, chat_obj)

    bot_verif = getattr(chat_obj, "bot_verification", None) or getattr(
        user_obj, "bot_verification", None
    )
    bot_verif_desc = _opt_str(bot_verif, "custom_description")
    birthday = _format_birthday(
        getattr(chat_obj, "birthday", None) or getattr(user_obj, "birthday", None)
    )
    personal_channel = getattr(chat_obj, "personal_channel", None) or getattr(
        user_obj, "personal_channel", None
    )
    common_chats = _first_attr(
        lambda o: _opt_int(o, "common_chats"), user_obj, chat_obj
    )
    gift_count = _first_attr(lambda o: _opt_int(o, "gift_count"), chat_obj, user_obj)
    rating = getattr(chat_obj, "rating", None) or getattr(user_obj, "rating", None)
    rating_level = _opt_int(rating, "level")

    bot_caps: list[str] = []
    if is_bot:
        if _opt_bool(user_obj, "can_join_groups") is not None:
            bot_caps.append(
                f"Join Groups: {'Yes' if user_obj.can_join_groups else 'No'}"
            )
        if _opt_bool(user_obj, "can_read_all_group_messages") is not None:
            privacy = "Off" if user_obj.can_read_all_group_messages else "On"
            bot_caps.append(f"Privacy Mode: {privacy}")
        if _opt_bool(user_obj, "inline_need_location"):
            bot_caps.append("Inline Location")
        if _opt_bool(user_obj, "has_main_web_app"):
            bot_caps.append("Main Web App")
        if _opt_bool(user_obj, "has_topics"):
            bot_caps.append("Forum Topics")
        active_users = _opt_int(user_obj, "active_users_count")
        if active_users is not None:
            bot_caps.append(f"Monthly Active Users: {active_users:,}")

    restrictions = _format_restrictions(user_obj, chat_obj)
    bio = _first_attr(lambda o: _opt_str(o, "bio"), chat_obj, user_obj)

    return {
        "uid": uid,
        "username": username,
        "is_bot": is_bot,
        "first_name": first_name,
        "last_name": last_name,
        "extra_usernames": extra_usernames,
        "dc_id": dc_id,
        "lang": lang,
        "premium": premium,
        "status_val": status_val if isinstance(status_val, UserStatus) else None,
        "last_seen_dt": last_seen_dt,
        "badges": badges,
        "bot_verif_desc": bot_verif_desc,
        "birthday": birthday,
        "personal_channel": personal_channel,
        "common_chats": common_chats,
        "gift_count": gift_count,
        "rating_level": rating_level,
        "bot_caps": bot_caps,
        "restrictions": restrictions,
        "bio": bio,
    }


async def _collect_group_data(client, chat, uid: int) -> dict:
    member_info: dict = {
        "in_group": chat.type in (ChatType.GROUP, ChatType.SUPERGROUP, ChatType.FORUM),
        "status": None,
        "custom_title": None,
        "joined_dt": None,
        "until_dt": None,
        "invited_by": None,
        "promoted_by": None,
        "privileges": [],
        "approved": False,
        "warns": None,
    }
    if not member_info["in_group"]:
        return member_info

    try:
        chat_member = await client.get_chat_member(chat.id, uid)
        status = getattr(chat_member, "status", None)
        if isinstance(status, ChatMemberStatus):
            member_info["status"] = _MEMBER_STATUS_LABELS.get(status, str(status))
        else:
            member_info["status"] = str(status)
        member_info["custom_title"] = _opt_str(chat_member, "custom_title") or _opt_str(
            chat_member, "tag"
        )
        member_info["joined_dt"] = _opt_dt(chat_member, "joined_date")
        member_info["until_dt"] = _opt_dt(chat_member, "until_date")
        member_info["invited_by"] = getattr(chat_member, "invited_by", None)
        member_info["promoted_by"] = getattr(chat_member, "promoted_by", None)
        member_info["privileges"] = _extract_member_privileges(
            getattr(chat_member, "privileges", None)
        )
    except RPCError, ValueError:
        pass

    member_info["approved"] = bool(is_approved(chat.id, uid))

    try:
        warn_data = await asyncio.to_thread(warns_sql.get_warns, uid, chat.id)
        if warn_data and warn_data[0]:
            num_warns, reasons = warn_data
            limit, _ = await asyncio.to_thread(warns_sql.get_warn_setting, chat.id)
            member_info["warns"] = (num_warns, limit, reasons or [])
    except Exception:
        pass

    return member_info


def _collect_role_and_modules(uid: int, chat_id: int) -> tuple[str | None, list[str]]:
    role = next((name for name, matcher in _ROLE_LABELS if matcher(uid)), None)

    from Mikobot.__main__ import USER_INFO

    module_blocks: list[str] = []
    for mod in USER_INFO:
        try:
            mod_info = mod.__user_info__(uid).strip()
        except TypeError:
            mod_info = mod.__user_info__(uid, chat_id).strip()
        if mod_info:
            module_blocks.append(mod_info)
    return role, module_blocks


def _build_user_html(
    data: dict, group: dict, role: str | None, module_blocks: list[str]
) -> str:
    uid = data["uid"]
    lines = [
        "<b><u>🤖 Bot Information</u></b>"
        if data["is_bot"]
        else "<b><u>👤 User Information</u></b>",
        "",
        f"<b>ID:</b> <code>{uid}</code>",
    ]
    if data["first_name"]:
        lines.append(f"<b>First Name:</b> {escape(data['first_name'])}")
    if data["last_name"]:
        lines.append(f"<b>Last Name:</b> {escape(data['last_name'])}")
    if data["username"]:
        lines.append(f"<b>Username:</b> @{escape(data['username'])}")
    if data["extra_usernames"]:
        formatted = ", ".join(
            f"<code>@{escape(u)}</code>" for u in data["extra_usernames"]
        )
        lines.append(f"<b>Collectible Usernames:</b> {formatted}")
    lines.append(f"<b>Permalink:</b> {mention_html(uid, 'link')}")
    if data["dc_id"] is not None:
        lines.append(f"<b>DC ID:</b> <code>DC-{data['dc_id']}</code>")
    if data["lang"]:
        lines.append(f"<b>Language:</b> <code>{escape(data['lang'])}</code>")

    profile_lines: list[str] = []
    if not data["is_bot"]:
        profile_lines.append(
            f"<b>Premium User:</b> {'Yes' if data['premium'] else 'No'}"
        )
    if data["status_val"] is not None:
        status_text = _USER_STATUS_LABELS.get(
            data["status_val"], data["status_val"].name.title()
        )
        last_seen = _format_tg_time(data["last_seen_dt"])
        if data["status_val"] == UserStatus.OFFLINE and last_seen:
            status_text = f"{status_text} ({last_seen})"
        profile_lines.append(f"<b>Last Seen:</b> {status_text}")
    if data["badges"]:
        profile_lines.append(f"<b>Flags:</b> <i>{', '.join(data['badges'])}</i>")
    if data["bot_verif_desc"]:
        profile_lines.append(
            f"<b>Bot Verification:</b> <i>{escape(data['bot_verif_desc'])}</i>"
        )
    if data["birthday"]:
        profile_lines.append(f"<b>Birthday:</b> <code>{data['birthday']}</code>")
    pc_html = _format_channel_html(data["personal_channel"])
    if pc_html:
        profile_lines.append(f"<b>Personal Channel:</b> {pc_html}")
    if data["common_chats"] is not None:
        profile_lines.append(
            f"<b>Common Chats:</b> <code>{data['common_chats']}</code>"
        )
    if data["gift_count"]:
        profile_lines.append(
            f"<b>Gifts Received:</b> <code>{data['gift_count']}</code>"
        )
    if data["rating_level"] is not None:
        profile_lines.append(
            f"<b>Stars Rating Level:</b> <code>{data['rating_level']}</code>"
        )
    if data["bot_caps"]:
        profile_lines.append(
            f"<b>Capabilities:</b> <i>{', '.join(data['bot_caps'])}</i>"
        )
    if data["restrictions"]:
        joined = escape("; ".join(data["restrictions"]))
        profile_lines.append(f"<b>Restrictions:</b> <tg-spoiler>{joined}</tg-spoiler>")

    if profile_lines:
        lines.append("")
        lines.extend(profile_lines)

    if data["bio"]:
        lines.append("")
        lines.append(f"<b>📝 Bio:</b>\n{_rich_quote_html(data['bio'])}")

    if group["in_group"]:
        group_lines: list[str] = []
        if group["status"]:
            group_lines.append(f"<b>Presence:</b> {group['status']}")
        if group["custom_title"]:
            group_lines.append(f"➲ <b>Admin Title:</b> {escape(group['custom_title'])}")
        joined = _format_tg_time(group["joined_dt"])
        if joined:
            group_lines.append(f"➲ <b>Joined:</b> {joined}")
        until = _format_tg_time(group["until_dt"])
        if until:
            group_lines.append(f"➲ <b>Until:</b> {until}")
        invited_ref = _format_user_reference_html(group["invited_by"])
        if invited_ref:
            group_lines.append(f"➲ <b>Invited By:</b> {invited_ref}")
        promoted_ref = _format_user_reference_html(group["promoted_by"])
        if promoted_ref:
            group_lines.append(f"➲ <b>Promoted By:</b> {promoted_ref}")
        if group["privileges"]:
            group_lines.append(
                f"➲ <b>Admin Rights:</b> <i>{', '.join(group['privileges'])}</i>"
            )
        if group["approved"]:
            group_lines.append("➲ <b>Approved:</b> This user is approved in this chat.")
        if group["warns"]:
            num_warns, limit, reasons = group["warns"]
            group_lines.append(f"➲ <b>Warnings:</b> <code>{num_warns}/{limit}</code>")
            if reasons:
                group_lines.append(
                    _rich_quote_html("\n".join(f"• {r}" for r in reasons[:5]))
                )

        if group_lines:
            lines.append("")
            lines.append("<b><u>👥 Group Membership</u></b>")
            lines.extend(group_lines)

    if role:
        lines.append("")
        lines.append(f"<b>🎖️ Role:</b> <u>{role}</u>")
    if module_blocks:
        lines.append("")
        lines.extend(module_blocks)

    return "\n".join(lines)


def _build_user_rich_blocks(
    data: dict,
    group: dict,
    role: str | None,
    module_blocks: list[str],
    user_obj,
    photo_path: str | None = None,
) -> list:
    uid = data["uid"]
    title = "🤖 Bot Information" if data["is_bot"] else "👤 User Information"
    blocks: list = []

    if photo_path:
        label = data["first_name"] or (
            f"@{data['username']}" if data["username"] else str(uid)
        )
        blocks.append(
            InputRichBlockPhoto(
                photo=InputMediaPhoto(media=photo_path),
                caption=RichBlockCaption(text=RichTextItalic(label)),
            )
        )

    blocks.append(InputRichBlockSectionHeading(text=RichTextBold(title), size=2))

    rows: list[list[RichBlockTableCell]] = [_table_row("ID", RichTextCode(str(uid)))]
    if data["first_name"]:
        rows.append(_table_row("First Name", data["first_name"]))
    if data["last_name"]:
        rows.append(_table_row("Last Name", data["last_name"]))
    if data["username"]:
        rows.append(
            _table_row(
                "Username",
                RichTextUrl(
                    f"@{data['username']}", url=f"https://t.me/{data['username']}"
                ),
            )
        )
    if data["extra_usernames"]:
        cells = []
        for idx, uname in enumerate(data["extra_usernames"]):
            if idx:
                cells.append(", ")
            cells.append(RichTextCode(f"@{uname}"))
        rows.append(_table_row("Collectible", cells))

    if isinstance(user_obj, User):
        mention_rt = RichTextTextMention(data["first_name"] or str(uid), user=user_obj)
    elif data["username"]:
        mention_rt = RichTextUrl("Open profile", url=f"https://t.me/{data['username']}")
    else:
        mention_rt = RichTextCode(f"tg://user?id={uid}")
    rows.append(_table_row("Permalink", mention_rt))

    if data["dc_id"] is not None:
        rows.append(_table_row("DC ID", RichTextCode(f"DC-{data['dc_id']}")))
    if data["lang"]:
        rows.append(_table_row("Language", RichTextCode(data["lang"])))
    if not data["is_bot"]:
        rows.append(_table_row("Premium", "Yes" if data["premium"] else "No"))
    if data["status_val"] is not None:
        status_label = _USER_STATUS_LABELS.get(
            data["status_val"], data["status_val"].name.title()
        )
        if data["status_val"] == UserStatus.OFFLINE and data["last_seen_dt"]:
            fallback = data["last_seen_dt"].strftime("%Y-%m-%d %H:%M UTC")
            status_rt = [
                status_label,
                " (",
                RichTextDateTime(
                    fallback, date=data["last_seen_dt"], date_time_format="dt"
                ),
                ")",
            ]
        else:
            status_rt = status_label
        rows.append(_table_row("Last Seen", status_rt))
    if data["badges"]:
        rows.append(_table_row("Flags", RichTextItalic(", ".join(data["badges"]))))
    if data["bot_verif_desc"]:
        rows.append(_table_row("Verification", RichTextItalic(data["bot_verif_desc"])))
    if data["birthday"]:
        rows.append(_table_row("Birthday", RichTextCode(data["birthday"])))

    pc_parts = _format_channel_parts(data["personal_channel"])
    if pc_parts:
        pc_label, pc_uname, pc_cid = pc_parts
        pc_rt = (
            RichTextUrl(pc_label, url=f"https://t.me/{pc_uname}")
            if pc_uname
            else f"{pc_label} ({pc_cid})"
        )
        rows.append(_table_row("Channel", pc_rt))
    if data["common_chats"] is not None:
        rows.append(_table_row("Common Chats", RichTextCode(str(data["common_chats"]))))
    if data["gift_count"]:
        rows.append(_table_row("Gifts", RichTextCode(str(data["gift_count"]))))
    if data["rating_level"] is not None:
        rows.append(_table_row("Stars Level", RichTextCode(str(data["rating_level"]))))
    if data["restrictions"]:
        rows.append(
            _table_row("Restrictions", RichTextSpoiler("; ".join(data["restrictions"])))
        )

    blocks.append(
        InputRichBlockTable(
            cells=rows,
            is_bordered=True,
            is_striped=True,
            is_compact=True,
        )
    )

    if data["bio"]:
        blocks.append(InputRichBlockDivider())
        blocks.append(_rich_quote_block(data["bio"], "📝 Bio"))

    if data["bot_caps"]:
        blocks.append(
            InputRichBlockDetails(
                summary=RichTextBold("🤖 Bot Capabilities"),
                blocks=[
                    InputRichBlockList(
                        items=[
                            InputRichBlockListItem(
                                blocks=[InputRichBlockParagraph(text=cap)]
                            )
                            for cap in data["bot_caps"]
                        ]
                    )
                ],
                is_open=False,
            )
        )

    if group["in_group"]:
        member_rows: list[list[RichBlockTableCell]] = []
        if group["status"]:
            member_rows.append(_table_row("Presence", group["status"]))
        if group["custom_title"]:
            member_rows.append(_table_row("Admin Title", group["custom_title"]))
        if group["joined_dt"]:
            member_rows.append(
                _table_row(
                    "Joined",
                    RichTextDateTime(
                        group["joined_dt"].strftime("%Y-%m-%d %H:%M UTC"),
                        date=group["joined_dt"],
                        date_time_format="dt",
                    ),
                )
            )
        if group["until_dt"]:
            member_rows.append(
                _table_row(
                    "Until",
                    RichTextDateTime(
                        group["until_dt"].strftime("%Y-%m-%d %H:%M UTC"),
                        date=group["until_dt"],
                        date_time_format="dt",
                    ),
                )
            )
        for col_label, ref_user in (
            ("Invited By", group["invited_by"]),
            ("Promoted By", group["promoted_by"]),
        ):
            ref_uid = _opt_int(ref_user, "id")
            if ref_uid is not None:
                ref_name = _opt_str(ref_user, "first_name") or str(ref_uid)
                ref_uname = _opt_str(ref_user, "username")
                ref_rt = (
                    RichTextUrl(ref_name, url=f"https://t.me/{ref_uname}")
                    if ref_uname
                    else RichTextCode(f"{ref_name} ({ref_uid})")
                )
                member_rows.append(_table_row(col_label, ref_rt))
        if group["approved"]:
            member_rows.append(_table_row("Approved", "Yes (this chat)"))
        if group["warns"]:
            num_warns, limit, _ = group["warns"]
            member_rows.append(
                _table_row("Warnings", RichTextCode(f"{num_warns}/{limit}"))
            )

        if member_rows or group["privileges"]:
            blocks.append(InputRichBlockDivider())
            blocks.append(
                InputRichBlockSectionHeading(
                    text=RichTextBold("👥 Group Membership"), size=4
                )
            )
            if member_rows:
                blocks.append(
                    InputRichBlockTable(
                        cells=member_rows,
                        is_bordered=True,
                        is_striped=True,
                        is_compact=True,
                    )
                )
            if group["privileges"]:
                blocks.append(
                    InputRichBlockDetails(
                        summary=RichTextBold("🛡️ Admin Privileges"),
                        blocks=[
                            InputRichBlockList(
                                items=[
                                    InputRichBlockListItem(
                                        blocks=[InputRichBlockParagraph(text=p)]
                                    )
                                    for p in group["privileges"]
                                ]
                            )
                        ],
                        is_open=False,
                    )
                )
            if group["warns"] and group["warns"][2]:
                blocks.append(
                    InputRichBlockDetails(
                        summary=RichTextBold("⚠️ Warning Reasons"),
                        blocks=[
                            InputRichBlockList(
                                items=[
                                    InputRichBlockListItem(
                                        blocks=[InputRichBlockParagraph(text=str(r))]
                                    )
                                    for r in group["warns"][2][:5]
                                ]
                            )
                        ],
                        is_open=False,
                    )
                )

    extra_items: list[InputRichBlockListItem] = []
    if role:
        extra_items.append(
            InputRichBlockListItem(
                blocks=[
                    InputRichBlockParagraph(
                        text=[RichTextBold("Bot Role: "), RichTextUnderline(role)]
                    )
                ]
            )
        )
    for mod_html in module_blocks:
        for line in _strip_html(mod_html).splitlines():
            clean = line.strip()
            if not clean:
                continue
            if ":" in clean:
                k, v = clean.split(":", 1)
                rt = [RichTextBold(f"{k.strip()}: "), v.strip()]
            else:
                rt = clean
            extra_items.append(
                InputRichBlockListItem(blocks=[InputRichBlockParagraph(text=rt)])
            )

    if extra_items:
        blocks.append(
            InputRichBlockDetails(
                summary=RichTextBold("🧩 Role & Network"),
                blocks=[InputRichBlockList(items=extra_items)],
                is_open=True,
            )
        )

    return blocks


def _collect_chat_data(chat_obj) -> dict:
    ctype = getattr(chat_obj, "type", None)
    if ctype == ChatType.CHANNEL:
        header = "📢 Channel Information"
        type_label = "Channel"
    elif ctype == ChatType.FORUM or _opt_bool(chat_obj, "is_forum"):
        header = "🧵 Forum Information"
        type_label = "Forum Supergroup"
    elif ctype == ChatType.SUPERGROUP:
        header = "👥 Supergroup Information"
        type_label = "Supergroup"
    else:
        header = "👥 Group Information"
        type_label = "Group"

    username = _opt_str(chat_obj, "username")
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

    return {
        "id": chat_obj.id,
        "header": header,
        "type_label": type_label,
        "title": _opt_str(chat_obj, "title"),
        "username": username,
        "extra_usernames": _collect_usernames(username, chat_obj),
        "dc_id": _opt_int(chat_obj, "dc_id"),
        "members_count": _opt_int(chat_obj, "members_count"),
        "online_count": _opt_int(chat_obj, "online_count"),
        "admins_count": _opt_int(chat_obj, "admins_count"),
        "banned_count": _opt_int(chat_obj, "banned_count"),
        "level": _opt_int(chat_obj, "level"),
        "boosts": _opt_int(chat_obj, "boosts_applied"),
        "badges": _collect_badges(chat_obj),
        "flags": flags,
        "slow_mode": _opt_int(chat_obj, "slow_mode_delay"),
        "auto_delete": _opt_int(chat_obj, "message_auto_delete_time"),
        "linked_chat": getattr(chat_obj, "linked_chat", None),
        "linked_chat_id": _opt_int(chat_obj, "linked_chat_id"),
        "sticker_set": _opt_str(chat_obj, "sticker_set_name"),
        "emoji_set": _opt_str(chat_obj, "custom_emoji_sticker_set_name"),
        "restrictions": _format_restrictions(chat_obj),
        "description": _opt_str(chat_obj, "description"),
    }


def _build_chat_html(data: dict) -> str:
    lines = [
        f"<b><u>{data['header']}</u></b>",
        "",
        f"<b>ID:</b> <code>{data['id']}</code>",
        f"<b>Type:</b> <i>{data['type_label']}</i>",
    ]
    if data["title"]:
        lines.append(f"<b>Title:</b> {escape(data['title'])}")
    if data["username"]:
        lines.append(f"<b>Username:</b> @{escape(data['username'])}")
    if data["extra_usernames"]:
        formatted = ", ".join(
            f"<code>@{escape(u)}</code>" for u in data["extra_usernames"]
        )
        lines.append(f"<b>Collectible Usernames:</b> {formatted}")
    if data["username"]:
        lines.append(
            f'<b>Permalink:</b> <a href="https://t.me/{escape(data["username"])}">link</a>'
        )
    else:
        lines.append(f"<b>Permalink:</b> {mention_html(data['id'], 'link')}")
    if data["dc_id"] is not None:
        lines.append(f"<b>DC ID:</b> <code>DC-{data['dc_id']}</code>")

    stats_lines: list[str] = []
    if data["members_count"] is not None:
        stats_lines.append(f"<b>Members:</b> <code>{data['members_count']:,}</code>")
    if data["online_count"] is not None:
        stats_lines.append(f"<b>Online:</b> <code>{data['online_count']:,}</code>")
    if data["admins_count"] is not None:
        stats_lines.append(f"<b>Admins:</b> <code>{data['admins_count']:,}</code>")
    if data["banned_count"] is not None:
        stats_lines.append(f"<b>Banned:</b> <code>{data['banned_count']:,}</code>")
    if data["level"] is not None or data["boosts"] is not None:
        boost_str = f"Level <code>{data['level'] or 0}</code>"
        if data["boosts"] is not None:
            boost_str += f" (<code>{data['boosts']}</code> boosts)"
        stats_lines.append(f"<b>Boosts:</b> {boost_str}")
    if stats_lines:
        lines.append("")
        lines.extend(stats_lines)

    settings_lines: list[str] = []
    if data["badges"]:
        settings_lines.append(f"<b>Flags:</b> <i>{', '.join(data['badges'])}</i>")
    if data["flags"]:
        settings_lines.append(f"<b>Settings:</b> <i>{', '.join(data['flags'])}</i>")
    if data["slow_mode"]:
        settings_lines.append(
            f"<b>Slow Mode:</b> <code>{_format_duration(data['slow_mode'])}</code>"
        )
    if data["auto_delete"]:
        settings_lines.append(
            f"<b>Auto-Delete:</b> <code>{_format_duration(data['auto_delete'])}</code>"
        )
    linked_html = _format_channel_html(data["linked_chat"])
    if linked_html:
        settings_lines.append(f"<b>Linked Chat:</b> {linked_html}")
    elif data["linked_chat_id"] is not None:
        settings_lines.append(
            f"<b>Linked Chat ID:</b> <code>{data['linked_chat_id']}</code>"
        )
    if data["sticker_set"]:
        esc = escape(data["sticker_set"])
        settings_lines.append(
            f'<b>Sticker Set:</b> <a href="https://t.me/addstickers/{esc}">{esc}</a>'
        )
    if data["emoji_set"]:
        esc = escape(data["emoji_set"])
        settings_lines.append(
            f'<b>Emoji Set:</b> <a href="https://t.me/addemoji/{esc}">{esc}</a>'
        )
    if data["restrictions"]:
        joined = escape("; ".join(data["restrictions"]))
        settings_lines.append(f"<b>Restrictions:</b> <tg-spoiler>{joined}</tg-spoiler>")
    if settings_lines:
        lines.append("")
        lines.extend(settings_lines)

    if data["description"]:
        lines.append("")
        lines.append(f"<b>📝 Description:</b>\n{_rich_quote_html(data['description'])}")

    return "\n".join(lines)


def _build_chat_rich_blocks(data: dict, photo_path: str | None = None) -> list:
    blocks: list = []
    if photo_path:
        blocks.append(
            InputRichBlockPhoto(
                photo=InputMediaPhoto(media=photo_path),
                caption=RichBlockCaption(
                    text=RichTextItalic(data["title"] or str(data["id"]))
                ),
            )
        )

    blocks.append(
        InputRichBlockSectionHeading(text=RichTextBold(data["header"]), size=2)
    )

    rows: list[list[RichBlockTableCell]] = [
        _table_row("ID", RichTextCode(str(data["id"]))),
        _table_row("Type", RichTextItalic(data["type_label"])),
    ]
    if data["title"]:
        rows.append(_table_row("Title", data["title"]))
    if data["username"]:
        rows.append(
            _table_row(
                "Username",
                RichTextUrl(
                    f"@{data['username']}", url=f"https://t.me/{data['username']}"
                ),
            )
        )
    if data["extra_usernames"]:
        rows.append(
            _table_row(
                "Collectible",
                RichTextCode(", ".join(f"@{u}" for u in data["extra_usernames"])),
            )
        )
    if data["dc_id"] is not None:
        rows.append(_table_row("DC ID", RichTextCode(f"DC-{data['dc_id']}")))
    if data["members_count"] is not None:
        rows.append(_table_row("Members", RichTextCode(f"{data['members_count']:,}")))
    if data["online_count"] is not None:
        rows.append(_table_row("Online", RichTextCode(f"{data['online_count']:,}")))
    if data["admins_count"] is not None:
        rows.append(_table_row("Admins", RichTextCode(f"{data['admins_count']:,}")))
    if data["banned_count"] is not None:
        rows.append(_table_row("Banned", RichTextCode(f"{data['banned_count']:,}")))
    if data["level"] is not None or data["boosts"] is not None:
        boost_str = f"Level {data['level'] or 0}"
        if data["boosts"] is not None:
            boost_str += f" ({data['boosts']} boosts)"
        rows.append(_table_row("Boosts", RichTextCode(boost_str)))
    if data["slow_mode"]:
        rows.append(
            _table_row("Slow Mode", RichTextCode(_format_duration(data["slow_mode"])))
        )
    if data["auto_delete"]:
        rows.append(
            _table_row(
                "Auto-Delete", RichTextCode(_format_duration(data["auto_delete"]))
            )
        )

    linked_parts = _format_channel_parts(data["linked_chat"])
    if linked_parts:
        lc_label, lc_uname, lc_cid = linked_parts
        lc_rt = (
            RichTextUrl(lc_label, url=f"https://t.me/{lc_uname}")
            if lc_uname
            else f"{lc_label} ({lc_cid})"
        )
        rows.append(_table_row("Linked Chat", lc_rt))
    elif data["linked_chat_id"] is not None:
        rows.append(
            _table_row("Linked Chat", RichTextCode(str(data["linked_chat_id"])))
        )

    if data["sticker_set"]:
        rows.append(
            _table_row(
                "Sticker Set",
                RichTextUrl(
                    data["sticker_set"],
                    url=f"https://t.me/addstickers/{data['sticker_set']}",
                ),
            )
        )
    if data["emoji_set"]:
        rows.append(
            _table_row(
                "Emoji Set",
                RichTextUrl(
                    data["emoji_set"],
                    url=f"https://t.me/addemoji/{data['emoji_set']}",
                ),
            )
        )
    if data["restrictions"]:
        rows.append(
            _table_row("Restrictions", RichTextSpoiler("; ".join(data["restrictions"])))
        )

    blocks.append(
        InputRichBlockTable(
            cells=rows,
            is_bordered=True,
            is_striped=True,
            is_compact=True,
        )
    )

    if data["description"]:
        blocks.append(InputRichBlockDivider())
        blocks.append(_rich_quote_block(data["description"], "📝 Description"))

    if data["badges"] or data["flags"]:
        setting_items = [
            InputRichBlockListItem(blocks=[InputRichBlockParagraph(text=item)])
            for item in [*data["badges"], *data["flags"]]
        ]
        blocks.append(
            InputRichBlockDetails(
                summary=RichTextBold("⚙️ Flags & Settings"),
                blocks=[InputRichBlockList(items=setting_items)],
                is_open=False,
            )
        )

    return blocks


def _build_rich_action_buttons(chat_obj, user_obj) -> list[RichMessageButton]:
    buttons: list[RichMessageButton] = [
        RichMessageButton(
            text="📋 Copy ID",
            copy_text=CopyTextButton(text=str(chat_obj.id)),
            style=ButtonStyle.DEFAULT,
        )
    ]
    username = _first_attr(lambda o: _opt_str(o, "username"), chat_obj, user_obj)
    if username:
        is_user = getattr(chat_obj, "type", None) in (ChatType.PRIVATE, ChatType.BOT)
        buttons.append(
            RichMessageButton(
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
        buttons.append(
            RichMessageButton(
                text="📢 Personal Channel",
                url=f"https://t.me/{pc_username}",
                style=ButtonStyle.SUCCESS,
            )
        )

    linked_chat = getattr(chat_obj, "linked_chat", None)
    lc_username = _opt_str(linked_chat, "username")
    if lc_username and lc_username != username:
        buttons.append(
            RichMessageButton(
                text="💬 Linked Chat",
                url=f"https://t.me/{lc_username}",
                style=ButtonStyle.SUCCESS,
            )
        )
    return buttons


def _build_inline_markup(chat_obj, user_obj) -> InlineKeyboardMarkup | None:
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


def _ephemeral_params_for(message: Message) -> EphemeralMessageParameters | None:
    from_user = getattr(message, "from_user", None)
    uid = _opt_int(from_user, "id")
    if uid is None or uid == ChatID.FAKE_CHANNEL or _opt_bool(from_user, "is_bot"):
        return None
    return EphemeralMessageParameters(receiver_user_id=uid)


def _reply_params_for(message: Message) -> ReplyParameters | None:
    ephem_id = _opt_int(message, "ephemeral_message_id")
    if ephem_id is not None:
        return ReplyParameters(ephemeral_message_id=ephem_id)
    msg_id = _opt_int(message, "id")
    if msg_id is not None:
        return ReplyParameters(message_id=msg_id)
    return None


def _finalize_rich_message(
    blocks: list, buttons: list[RichMessageButton]
) -> InputRichMessage:
    final_blocks = list(blocks)
    if buttons:
        final_blocks.append(InputRichBlockButtons(buttons=buttons, align="center"))
    now = datetime.now(UTC)
    final_blocks.append(
        InputRichBlockFooter(
            text=[
                RichTextItalic("Fetched by "),
                RichTextBold(BOT_NAME),
                " • ",
                RichTextDateTime(
                    now.strftime("%Y-%m-%d %H:%M UTC"), date=now, date_time_format="dt"
                ),
            ]
        )
    )
    return InputRichMessage(blocks=final_blocks)


@on_message(filters.command(["info", "book"]), chained=True)
async def info(client, message: Message):
    chat = message.chat
    args = message.command[1:] if len(message.command) > 1 else []
    ephemeral_params = _ephemeral_params_for(message)
    reply_params = _reply_params_for(message)
    thread_id = _opt_int(message, "message_thread_id")

    async def send_ephemeral_notice(text: str) -> None:
        if hasattr(client, "send_message"):
            try:
                await client.send_message(
                    chat.id,
                    text,
                    parse_mode=ParseMode.HTML,
                    ephemeral_message_parameters=ephemeral_params,
                    reply_parameters=reply_params,
                    message_thread_id=thread_id,
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
                return
            except RPCError, TypeError, Exception:
                pass
        await message.reply_text(
            text,
            parse_mode=ParseMode.HTML,
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )

    userid, premium = await _resolve_target(client, message, args)
    if not userid:
        await send_ephemeral_notice(_UNAVAILABLE_TEXT)
        return

    try:
        chat_obj = await client.get_chat(userid)
    except RPCError, Exception:
        await send_ephemeral_notice(_UNAVAILABLE_TEXT)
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
        user_data = _collect_user_data(chat_obj, user_obj, premium)
        group_data = await _collect_group_data(client, chat, chat_obj.id)
        role, module_blocks = _collect_role_and_modules(chat_obj.id, chat.id)
        head = _build_user_html(user_data, group_data, role, module_blocks)

        def build_blocks(photo_path):
            return _build_user_rich_blocks(
                user_data, group_data, role, module_blocks, user_obj, photo_path
            )
    else:
        chat_data = _collect_chat_data(chat_obj)
        head = _build_chat_html(chat_data)

        def build_blocks(photo_path):
            return _build_chat_rich_blocks(chat_data, photo_path)

    rich_buttons = _build_rich_action_buttons(chat_obj, user_obj)
    photo = getattr(chat_obj, "photo", None)

    async def _try_send_rich(photo_path: str | None) -> bool:
        if not hasattr(client, "send_rich_message"):
            return False
        rich_msg = _finalize_rich_message(build_blocks(photo_path), rich_buttons)
        attempts = [ephemeral_params]
        if ephemeral_params is not None:
            attempts.append(None)
        for ephem in attempts:
            try:
                await client.send_rich_message(
                    chat.id,
                    rich_message=rich_msg,
                    ephemeral_message_parameters=ephem,
                    reply_parameters=reply_params,
                    message_thread_id=thread_id,
                )
                return True
            except RPCError, Exception:
                continue
        return False

    if INFOPIC and photo:
        try:
            with tempfile.TemporaryDirectory(prefix="yae-info-") as tempdir:
                photo_path = os.path.join(tempdir, f"{chat_obj.id}.png")
                await client.download_media(photo, file_name=photo_path)
                if await _try_send_rich(photo_path):
                    return
                if _plain_len(head) <= 1024:
                    await message.reply_photo(
                        photo=photo_path,
                        caption=head,
                        parse_mode=ParseMode.HTML,
                        reply_markup=_build_inline_markup(chat_obj, user_obj),
                    )
                    return
        except RPCError, OSError, Exception:
            pass

    if await _try_send_rich(None):
        return

    inline_markup = _build_inline_markup(chat_obj, user_obj)
    try:
        if hasattr(client, "send_message") and ephemeral_params is not None:
            try:
                await client.send_message(
                    chat.id,
                    head,
                    parse_mode=ParseMode.HTML,
                    ephemeral_message_parameters=ephemeral_params,
                    reply_parameters=reply_params,
                    message_thread_id=thread_id,
                    reply_markup=inline_markup,
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
                return
            except RPCError, TypeError, Exception:
                pass
        kwargs = {
            "parse_mode": ParseMode.HTML,
            "link_preview_options": LinkPreviewOptions(is_disabled=True),
        }
        if inline_markup is not None:
            kwargs["reply_markup"] = inline_markup
        await message.reply_text(head, **kwargs)
    except RPCError:
        await message.reply_text(escape(head), parse_mode=ParseMode.HTML)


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
