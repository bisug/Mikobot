"""Permission and chat-action gates, enforced before a handler runs.

kurigram calls handlers as ``handler(client, update)`` and has no middleware,
so the registry in ``Mikobot.events`` calls ``enforce`` before it calls the
handler and hands it the same two things.

Order matters: ``@a`` above ``@b`` must run first, and tags are prepended so the
list order matches the source order.
"""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager, suppress

from pyrogram.enums import ChatAction, ChatMemberStatus, ChatType
from pyrogram.errors import RPCError

from Mikobot.logger import LOGGER
from Mikobot.utils.consts import ChatID
from Mikobot.utils.ephemeral import send_ephemeral

# Telegram drops a chat action roughly five seconds after it is sent, so the
# indicator is repeated on this interval while the handler runs.
CHAT_ACTION_INTERVAL = 5.0

# The names the decorators use, and the kurigram actions behind them.
CHAT_ACTIONS = {
    "typing": ChatAction.TYPING,
    "upload_photo": ChatAction.UPLOAD_PHOTO,
    "upload_document": ChatAction.UPLOAD_DOCUMENT,
    "choose_sticker": ChatAction.CHOOSE_STICKER,
}


def requirement(**spec):
    """Attach a gate to a handler. Runs outermost-first, like the old wrappers."""

    def decorator(func):
        func.requirements = (spec, *getattr(func, "requirements", ()))
        return func

    return decorator


def chain(func):
    """Mark a handler that lets the next matching handler run as well.

    The registry in ``Mikobot.events`` walks the handlers in order and stops at
    the first one that is not chained, so the marker is all this has to do.
    """
    func.chained = True
    return func


async def _action_reply(event, text, client=None):
    """Reply through whatever event we were handed, matching the old behaviour."""
    # A message replies ephemerally in groups when possible; a callback query answers.
    reply_text = getattr(event, "reply_text", None)
    if reply_text is not None:
        return await send_ephemeral(event, text, client=client)
    answer = getattr(event, "answer", None)
    if answer is not None:
        return await answer(text)
    message = getattr(event, "message", None)
    if message is not None:
        return await send_ephemeral(message, text, client=client)
    return None


async def _silently_drop(event):
    """When DEL_CMDS is set, delete a bare command from an unauthorized user."""
    message = getattr(event, "message", None) or event
    text = getattr(message, "text", None)
    if text and " " not in text:
        try:
            await message.delete()
        except Exception:
            return False
    return True


def end_unit_of_work() -> None:
    """Discard any database state this update left staged.

    Imported lazily because Database.sql imports Mikobot, so importing it at the
    top of this module would be circular.
    """
    try:
        from Database.sql import SESSION

        if SESSION is not None:
            SESSION.end_unit_of_work()
    except Exception:
        LOGGER.exception("Could not clear staged database state")


async def _action_loop(client, chat_id, action):
    try:
        while True:
            await asyncio.sleep(CHAT_ACTION_INTERVAL)
            try:
                await client.send_chat_action(chat_id, action)
            except Exception:
                return
    except asyncio.CancelledError:
        return


@asynccontextmanager
async def _repeat_action(client, chat_id, action):
    """Keep the chat action alive while the handler runs."""
    task = asyncio.create_task(_action_loop(client, chat_id, action))
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def _chat(event):
    chat = getattr(event, "chat", None)
    if chat is not None:
        return chat
    return getattr(getattr(event, "message", None), "chat", None)


def _chat_id(event):
    chat = _chat(event)
    return chat.id if chat is not None else None


async def _feature_toggle(chat_id, feature, fallback=False) -> bool:
    """Read a shared chat toggle off the event loop."""
    if chat_id is None:
        return fallback
    from Database.sql import toggle_sql

    try:
        return await asyncio.to_thread(toggle_sql.is_toggle_on, chat_id, feature)
    except Exception:
        LOGGER.exception("Could not read toggle %s for chat %s", feature, chat_id)
        return fallback


async def _admin_error_replies_enabled(event, spec) -> bool:
    """Whether an admin-required refusal should be shown in this chat."""
    if spec["kind"] != "admin":
        return True
    from Database.sql import toggle_sql

    return await _feature_toggle(_chat_id(event), toggle_sql.ADMIN_ERROR, fallback=True)


async def _anon_admin_trusted(event, user_id) -> bool:
    """Whether an anonymous admin holds every right except owner in this chat."""
    if user_id not in (ChatID.SERVICE_CHAT, ChatID.ANONYMOUS_ADMIN):
        return False
    from Database.sql import toggle_sql

    return await _feature_toggle(_chat_id(event), toggle_sql.ANON_ADMIN)


def _is_private(event):
    chat = _chat(event)
    # A private chat with a bot is its own type in kurigram.
    return getattr(chat, "type", None) in (ChatType.PRIVATE, ChatType.BOT)


def _event_parts(event):
    message = getattr(event, "message", None)
    chat = _chat(event)
    user = getattr(event, "from_user", None) or getattr(message, "from_user", None)
    return chat, user


async def enforce(client, event, handler) -> bool:
    """Run the gate. False means the handler must not run.

    The handler's tags decide what is checked; the checks themselves live
    here so that one place owns the wording of every refusal.
    """
    from Mikobot.plugins.helper_funcs import chat_status

    # Bot senders are dropped before any handler runs. Telegram usually never
    # delivers these at all, but where it does, the default has to be that a
    # bot's message is inert.
    if not await _bot_sender_allowed(client, event):
        return False
    if not await _bot_command_reviewed(client, event):
        return False

    async with AsyncExitStack() as stack:
        for spec in getattr(handler, "requirements", ()):
            action = spec.get("chat_action")
            if action:
                chat_action = CHAT_ACTIONS.get(action, ChatAction.TYPING)
                chat_id = _chat_id(event)
                if chat_id is not None:
                    # The first send is awaited here rather than left to the
                    # repeat: a handler that finishes before the loop ever runs
                    # the repeat would show no indicator at all.
                    await client.send_chat_action(chat_id, chat_action)
                    await stack.enter_async_context(
                        _repeat_action(
                            client,
                            chat_id,
                            chat_action,
                        )
                    )
                continue

            if spec["kind"] == "connection_status":
                resolved = await _connected_chat(client, event)
                if resolved is not None:
                    # kurigram hands the handler the client and the event and
                    # nothing else, so the linked chat rides on the event.
                    event.connected_chat = resolved
                elif _is_private(event):
                    await _action_reply(
                        event,
                        "Send /connect in a group that you and I have in common first.",
                        client=client,
                    )
                    return False
                continue

            denial = await _denial(client, event, spec, chat_status)
            if denial is not None:
                text, drop = denial
                if drop and await _silently_drop(event):
                    return False
                if await _admin_error_replies_enabled(event, spec):
                    await _action_reply(event, text, client=client)
                return False

    return True


async def _bot_sender_allowed(client, event) -> bool:
    """Whether a bot sender may run commands in this chat.

    Off by default. In "admin" mode the sending bot must itself be an admin,
    since that is the whole point of the mode. An explicit per-bot allow
    overrides the mode so a trusted automation bot can be permitted without
    opening the chat to every bot.
    """
    chat, user = _event_parts(event)
    if user is None or not getattr(user, "is_bot", False):
        return True
    # The bot's own messages need no gate, but be explicit.
    if chat is not None and user.id == client.me.id:
        return True

    from Database.sql import bot2bot_sql

    chat_id = _chat_id(event)
    if chat_id is None:
        return True
    try:
        mode, _skip, allowed = await asyncio.to_thread(bot2bot_sql.get_setting, chat_id)
    except Exception:
        # Fail closed: if the setting cannot be read, a bot gets no access.
        LOGGER.exception("Could not read the bot2bot setting for %s", chat_id)
        return False

    if str(user.id) in allowed:
        return True
    if mode == bot2bot_sql.MODE_OFF:
        return False
    if mode == bot2bot_sql.MODE_ALL:
        return True
    if chat is None or getattr(chat, "type", None) == ChatType.PRIVATE:
        return False
    try:
        member = await client.get_chat_member(chat.id, user.id)
    except RPCError, ValueError:
        return False
    return member.status in (
        ChatMemberStatus.OWNER,
        ChatMemberStatus.ADMINISTRATOR,
    )


async def _bot_command_reviewed(client, event) -> bool:
    """Whether a bot's command may run now.

    Only commands that change configuration are held for a human; anything
    else a bot sends is inert enough to run, since the mode check above has
    already decided the bot is allowed to act at all.
    """
    _chat, user = _event_parts(event)
    if user is None or not getattr(user, "is_bot", False):
        return True
    if getattr(event, "text", None) is None:
        # Non-text updates from a bot (joins, reactions) carry no command.
        return True
    if _chat_id(event) == client.me.id:
        return True

    from Mikobot.plugins import bot2bot

    # A replay of an approved command passes straight through, once.
    message_id = getattr(event, "id", None) or getattr(event, "message_id", None)
    if message_id is not None:
        key = f"{_chat_id(event)}:{message_id}"
        if key in bot2bot.APPROVED_ONCE:
            bot2bot.APPROVED_ONCE.discard(key)
            return True

    return await bot2bot.request_review(user, _event_parts(event)[0], event)


async def _connected_chat(client, event):
    from Mikobot.plugins import connection

    chat = _chat(event)
    user = getattr(event, "from_user", None)
    if chat is None or user is None:
        return None
    conn = await connection.connected(client, event, chat, user.id, need_admin=False)
    return await client.get_chat(conn) if conn else None


async def _denial(client, event, spec, status):
    """None to allow, otherwise (text, drop_silently) to deny with."""
    kind = spec["kind"]
    chat = _chat(event)
    user = getattr(event, "from_user", None)
    user_id = getattr(user, "id", None)
    is_anon_admin = user_id in (ChatID.SERVICE_CHAT, ChatID.ANONYMOUS_ADMIN)
    anon_trusted = await _anon_admin_trusted(event, user_id)

    if kind == "dev_plus":
        if user_id in status.DEV_USERS:
            return None
        return (
            "This is a developer-restricted command. "
            "You do not have permission to run this.",
            status.DEL_CMDS,
        )
    if kind == "sudo_plus":
        if status.is_sudo_plus(chat, user_id):
            return None
        return (
            "Who dis non-admin telling me what to do? You want a punch?",
            status.DEL_CMDS,
        )
    if kind == "support_plus":
        if status.is_support_plus(chat, user_id):
            return None
        return ("You do not have permission to use this command.", status.DEL_CMDS)
    if kind == "whitelist_plus":
        if status.is_whitelist_plus(chat, user_id):
            return None
        return (
            f"You don't have access to this.\nVisit @{status.SUPPORT_CHAT}",
            False,
        )

    if _is_private(event) and not (
        spec["only_dev"] or spec["only_sudo"] or spec["only_owner"]
    ):
        return None

    bot_member = user_member = None
    if spec["is_bot"] or spec["is_both"]:
        bot_member = await _member(client, chat, client.me.id)
    if spec["is_user"] or spec["is_both"]:
        user_member = await _member(client, chat, user_id)

    if spec["only_owner"]:
        if not (is_anon_admin or anon_trusted) and (
            status.is_owner(user_member) or user_id in status.DEV_USERS
        ):
            return None
        return ("Only the chat owner can perform this action.", False)
    if spec["only_dev"]:
        if user_id in status.DEV_USERS:
            return None
        return (
            "Hey little kid\nWho the hell are you to tell me what to execute on my server?",
            False,
        )
    if spec["only_sudo"]:
        if user_id in status.DRAGONS:
            return None
        return ("Who dis non-admin telling me what to do? You want a punch?", False)

    permission = spec["permission"]
    if permission and (spec["is_user"] or spec["is_both"]):
        if not (
            is_anon_admin
            or anon_trusted
            or status.granted(user_member, permission)
            or user_id in status.DRAGONS
        ):
            if spec["no_reply"]:
                return ("", True)
            return (f"You don't have permission to {permission}.", False)
    if permission and (spec["is_bot"] or spec["is_both"]):
        if not status.granted(bot_member, permission):
            if spec["no_reply"]:
                return ("", True)
            return (f"I don't have permission to {permission}.", False)

    if spec["is_bot"] and not status.is_admin(bot_member):
        return ("I'm not an admin here.", False)
    if spec["is_user"] and not (
        is_anon_admin
        or anon_trusted
        or status.is_admin(user_member)
        or user_id in status.DRAGONS
    ):
        return ("You are not an admin here.", False)
    return None


async def _member(client, chat, user_id):
    if chat is None or user_id is None:
        return None
    if getattr(chat, "type", None) == ChatType.PRIVATE:
        return None
    from Mikobot.plugins.helper_funcs.chat_status import ADMIN_CACHE, THREAD_LOCK

    with THREAD_LOCK:
        cached = ADMIN_CACHE.get(chat.id)
        if cached is not None and isinstance(cached, dict):
            return cached.get(user_id)

    from Mikobot.plugins.helper_funcs.chat_status import get_chat_administrators

    try:
        admins = await get_chat_administrators(chat.id, client)
        if admins:
            return admins.get(user_id)
    except Exception:
        pass

    try:
        member = await client.get_chat_member(chat.id, user_id)
        if member is not None:
            from Mikobot.plugins.helper_funcs.chat_status import is_admin

            if is_admin(member):
                with THREAD_LOCK:
                    cur = ADMIN_CACHE.get(chat.id)
                    if isinstance(cur, dict):
                        cur[user_id] = member
                    else:
                        ADMIN_CACHE[chat.id] = {user_id: member}
        return member
    except RPCError, ValueError:
        return None
