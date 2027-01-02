"""Shared federation helpers.

Kept separate from the plugin so enforcement and permission checks can be reused
without pulling command handlers into other modules.
"""

from __future__ import annotations

import ast
import asyncio
import html

from pyrogram.enums import ChatMemberStatus, ChatType, ParseMode
from pyrogram.errors import RPCError

import Database.sql.feds_sql as sql
from Database.sql import toggle_sql
from Mikobot import OWNER_ID, SUDO_USERS
from Mikobot.logger import LOGGER
from Mikobot.utils.consts import ChatID
from Mikobot.utils.parser import mention_html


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


async def enforce_fban(client, chat, user, *, notify: bool = True):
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
