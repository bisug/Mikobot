"""Helpers for sending and editing Telegram ephemeral bot replies cleanly."""

from __future__ import annotations

import inspect

from pyrogram.enums import ChatType
from pyrogram.errors import RPCError
from pyrogram.types import EphemeralMessageParameters, ReplyParameters

from Mikobot.config import RICH_MESSAGES
from Mikobot.utils.consts import ChatID

_NON_USER_IDS = (
    ChatID.FAKE_CHANNEL,
    ChatID.ANONYMOUS_ADMIN,
    ChatID.SERVICE_CHAT,
)


def opt_int(obj, attr: str) -> int | None:
    """Return an integer attribute, filtering booleans and unconfigured mocks."""
    val = getattr(obj, attr, None)
    return val if isinstance(val, int) and not isinstance(val, bool) else None


def opt_bool(obj, attr: str) -> bool | None:
    """Return a boolean attribute only when it is a real bool."""
    val = getattr(obj, attr, None)
    return val if isinstance(val, bool) else None


def ephemeral_params_for(
    event,
    *,
    receiver_user_id: int | None = None,
    allow_private: bool = False,
) -> EphemeralMessageParameters | None:
    """Build EphemeralMessageParameters for a human user when supported."""
    if not allow_private:
        chat = getattr(event, "chat", None)
        if getattr(chat, "type", None) == ChatType.PRIVATE:
            return None

    uid = receiver_user_id
    if uid is None:
        from_user = getattr(event, "from_user", None)
        uid = opt_int(from_user, "id")
        if opt_bool(from_user, "is_bot"):
            return None

    if uid is None or uid in _NON_USER_IDS:
        return None
    return EphemeralMessageParameters(receiver_user_id=uid)


def reply_params_for(message) -> ReplyParameters | None:
    """Build ReplyParameters targeting either an ephemeral or normal message."""
    ephem_id = opt_int(message, "ephemeral_message_id")
    if ephem_id is not None:
        return ReplyParameters(ephemeral_message_id=ephem_id)
    msg_id = opt_int(message, "id")
    if msg_id is not None:
        return ReplyParameters(message_id=msg_id)
    return None


def _clean_kwargs(kwargs: dict) -> dict:
    return {k: v for k, v in kwargs.items() if v is not None}


def _resolve_client(target, client):
    return client or getattr(target, "_client", None)


async def send_ephemeral(
    message,
    text: str,
    *,
    client=None,
    allow_private: bool = False,
    receiver_user_id: int | None = None,
    **kwargs,
):
    """Reply ephemerally to the caller, falling back to normal reply_text."""
    clean = _clean_kwargs(kwargs)
    ephem = ephemeral_params_for(
        message, receiver_user_id=receiver_user_id, allow_private=allow_private
    )
    active_client = _resolve_client(message, client)
    chat_id = opt_int(getattr(message, "chat", None), "id")

    if (
        active_client is not None
        and chat_id is not None
        and ephem is not None
        and hasattr(active_client, "send_message")
    ):
        send_kwargs = dict(clean)
        send_kwargs["ephemeral_message_parameters"] = ephem
        reply_params = reply_params_for(message)
        if reply_params is not None:
            send_kwargs["reply_parameters"] = reply_params
        thread_id = opt_int(message, "message_thread_id")
        if thread_id is not None:
            send_kwargs["message_thread_id"] = thread_id
        try:
            result = active_client.send_message(chat_id, text, **send_kwargs)
            if inspect.isawaitable(result):
                return await result
        except RPCError, TypeError, AttributeError:
            pass
        except Exception:
            pass

    return await message.reply_text(text, **clean)


async def send_ephemeral_rich(
    message,
    rich_message,
    *,
    client=None,
    allow_private: bool = True,
    receiver_user_id: int | None = None,
    **kwargs,
):
    """Send a rich message ephemerally, falling back to non-ephemeral rich message."""
    if not RICH_MESSAGES:
        return None
    clean = _clean_kwargs(kwargs)
    active_client = _resolve_client(message, client)
    chat_id = opt_int(getattr(message, "chat", None), "id")
    if (
        active_client is None
        or chat_id is None
        or not hasattr(active_client, "send_rich_message")
    ):
        return None

    ephem = ephemeral_params_for(
        message, receiver_user_id=receiver_user_id, allow_private=allow_private
    )
    attempts = [ephem, None] if ephem is not None else [None]
    reply_params = reply_params_for(message)
    thread_id = opt_int(message, "message_thread_id")

    for target_ephem in attempts:
        send_kwargs = dict(clean)
        send_kwargs["ephemeral_message_parameters"] = target_ephem
        if reply_params is not None:
            send_kwargs["reply_parameters"] = reply_params
        if thread_id is not None:
            send_kwargs["message_thread_id"] = thread_id
        try:
            result = active_client.send_rich_message(
                chat_id, rich_message=rich_message, **send_kwargs
            )
            if inspect.isawaitable(result):
                return await result
        except RPCError:
            continue
        except Exception:
            return None
    return None


async def send_ephemeral_photo(
    message,
    photo,
    *,
    caption: str = "",
    client=None,
    allow_private: bool = False,
    receiver_user_id: int | None = None,
    **kwargs,
):
    """Reply with an ephemeral photo, falling back to message.reply_photo."""
    clean = _clean_kwargs(kwargs)
    ephem = ephemeral_params_for(
        message, receiver_user_id=receiver_user_id, allow_private=allow_private
    )
    active_client = _resolve_client(message, client)
    chat_id = opt_int(getattr(message, "chat", None), "id")

    if (
        active_client is not None
        and chat_id is not None
        and ephem is not None
        and hasattr(active_client, "send_photo")
    ):
        send_kwargs = dict(clean)
        send_kwargs["caption"] = caption
        send_kwargs["ephemeral_message_parameters"] = ephem
        reply_params = reply_params_for(message)
        if reply_params is not None:
            send_kwargs["reply_parameters"] = reply_params
        thread_id = opt_int(message, "message_thread_id")
        if thread_id is not None:
            send_kwargs["message_thread_id"] = thread_id
        try:
            result = active_client.send_photo(chat_id, photo, **send_kwargs)
            if inspect.isawaitable(result):
                return await result
        except Exception:
            pass

    return await message.reply_photo(photo=photo, caption=caption, **clean)


async def send_ephemeral_document(
    message,
    document,
    *,
    client=None,
    allow_private: bool = False,
    receiver_user_id: int | None = None,
    **kwargs,
):
    """Reply with an ephemeral document, falling back to message.reply_document."""
    clean = _clean_kwargs(kwargs)
    ephem = ephemeral_params_for(
        message, receiver_user_id=receiver_user_id, allow_private=allow_private
    )
    active_client = _resolve_client(message, client)
    chat_id = opt_int(getattr(message, "chat", None), "id")

    if (
        active_client is not None
        and chat_id is not None
        and ephem is not None
        and hasattr(active_client, "send_document")
    ):
        send_kwargs = dict(clean)
        send_kwargs["ephemeral_message_parameters"] = ephem
        reply_params = reply_params_for(message)
        if reply_params is not None:
            send_kwargs["reply_parameters"] = reply_params
        thread_id = opt_int(message, "message_thread_id")
        if thread_id is not None:
            send_kwargs["message_thread_id"] = thread_id
        try:
            result = active_client.send_document(chat_id, document, **send_kwargs)
            if inspect.isawaitable(result):
                return await result
        except Exception:
            pass

    return await message.reply_document(document=document, **clean)


async def edit_ephemeral_or_reply(
    target,
    text: str | None = None,
    *,
    client=None,
    receiver_user_id: int | None = None,
    rich_message=None,
    **kwargs,
):
    """Edit an ephemeral message when possible, otherwise call edit_text."""
    if rich_message is not None and not RICH_MESSAGES:
        rich_message = None
    clean = _clean_kwargs(kwargs)
    if rich_message is not None:
        clean["rich_message"] = rich_message
    is_query = (
        hasattr(target, "message") and getattr(target, "message", None) is not None
    )
    msg = target.message if is_query else target
    ephem_id = opt_int(msg, "ephemeral_message_id")
    uid = (
        receiver_user_id
        or opt_int(getattr(msg, "receiver_user", None), "id")
        or (opt_int(getattr(target, "from_user", None), "id") if is_query else None)
    )
    active_client = _resolve_client(msg, client) or getattr(target, "_client", None)
    chat_id = opt_int(getattr(msg, "chat", None), "id")

    if (
        ephem_id is not None
        and uid is not None
        and chat_id is not None
        and active_client is not None
        and hasattr(active_client, "edit_ephemeral_message_text")
    ):
        try:
            result = active_client.edit_ephemeral_message_text(
                chat_id, uid, ephem_id, text=text, **clean
            )
            if inspect.isawaitable(result):
                return await result
        except RPCError, TypeError, AttributeError:
            pass

    return await msg.edit_text(text=text, **clean)
