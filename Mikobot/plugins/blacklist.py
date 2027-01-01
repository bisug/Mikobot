import asyncio
import html
import re
import unicodedata
from datetime import datetime, timezone
from functools import lru_cache

from pyrogram import filters
from pyrogram.enums import ChatType, ParseMode
from pyrogram.errors import RPCError
from pyrogram.types import ChatPermissions, Message

import Database.sql.blacklist_sql as sql
import Database.sql.log_channel_sql as sql_log
from Database.sql.approve_sql import is_approved
from Mikobot.events import on_message
from Mikobot.logger import LOGGER
from Mikobot.plugins.connection import connected
from Mikobot.plugins.disable import disableable
from Mikobot.plugins.helper_funcs.alternate import send_message, typing_action
from Mikobot.plugins.helper_funcs.chat_status import check_admin, is_user_admin
from Mikobot.plugins.helper_funcs.extraction import extract_text
from Mikobot.plugins.helper_funcs.misc import split_message
from Mikobot.plugins.helper_funcs.string_handling import extract_time
from Mikobot.plugins.log_channel import loggable
from Mikobot.plugins.warns import warn
from Mikobot.utils.filters import GROUPS
from Mikobot.utils.parser import mention_html


def normalize_text(text: str) -> str:
    """Fold a message so blocklists match through character obfuscation.

    "hînn therê" and "hi there" are the same message to a human reading it, and
    a blocklist that only ever saw the plain form would miss the first. NFKD
    strips the combining accents, and the curly apostrophe is folded to ASCII
    because Telegram auto-formats quotes on desktop clients.
    """
    text = unicodedata.normalize("NFKD", text)
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = text.replace("\u2019", "'").replace("\u02bc", "'")
    # Whitespace runs collapse to one space, so a message padded with extra
    # spaces or newlines still matches the trigger as it was typed.
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


_CONFUSABLE_CLASSES = {
    "a": "[aаa]",
    "b": "[bвb]",
    "c": "[cсc]",
    "e": "[eеe]",
    "h": "[hһh]",
    "i": "[iіi]",
    "j": "[jјj]",
    "k": "[kкk]",
    "m": "[mмm]",
    "o": "[oоo0]",
    "p": "[pрp]",
    "s": "[sѕs]",
    "t": "[tтt]",
    "x": "[xхx]",
    "y": "[yуy]",
}


def _wildcard_tokens(trigger: str):
    """Yield (kind, value) tokens for blocklist wildcard parsing.

    Supports \\*, \\?, \\\\ escapes, ** (any chars including spaces),
    * (non-space run), ? (single non-space char), and literals.
    """
    index = 0
    while index < len(trigger):
        char = trigger[index]
        if char == "\\":
            if index + 1 < len(trigger):
                yield ("literal", trigger[index + 1])
                index += 2
            else:
                yield ("literal", "\\")
                index += 1
        elif char == "*" and index + 1 < len(trigger) and trigger[index + 1] == "*":
            yield ("any", "**")
            index += 2
        elif char == "*":
            yield ("star", "*")
            index += 1
        elif char == "?":
            yield ("qmark", "?")
            index += 1
        else:
            yield ("literal", char)
            index += 1


def _has_wildcard_modifier(trigger: str) -> bool:
    return any(
        kind in ("star", "qmark", "any") for kind, _ in _wildcard_tokens(trigger)
    )


@lru_cache(maxsize=4096)
def _wildcard_pattern(trigger: str) -> str:
    """Translate blocklist modifiers into a regex body.

    ? matches exactly one non-space character, * matches any run of them,
    and ** matches any run of characters including spaces. A backslash
    escapes the next character literally. Everything else is literal.
    """
    out = []
    for kind, value in _wildcard_tokens(trigger):
        if kind == "qmark":
            out.append(r"[^\s]")
        elif kind == "star":
            out.append(r"[^\s]*")
        elif kind == "any":
            out.append(r".*")
        else:
            out.append(re.escape(value))
    return "".join(out)


@lru_cache(maxsize=4096)
def _base_pattern(trigger: str) -> re.Pattern:
    """Word-boundary match, or a free match when modifiers are present.

    Word-based matching is what makes "hi" not fire inside "this", so the
    boundary guard is kept for plain triggers. A trigger using an unescaped
    ? or * is a deliberate wildcard pattern, and a boundary there would stop
    "bit?" from matching "bits".
    """
    normalized = normalize_text(trigger)
    body = _wildcard_pattern(normalized)
    if _has_wildcard_modifier(normalized):
        return re.compile(body)
    return re.compile(r"(?<![\w])" + body + r"(?![\w])")


# Typed triggers are stored as "type:payload" so one composite primary key can
# hold them alongside plain words without a schema change.
TYPED_PREFIXES = (
    "prefix",
    "exact",
    "lookalike",
    "name",
    "username",
    "file",
    "forward",
    "inline",
    "stickerpack",
    "emojipack",
)


def parse_trigger(trigger: str):
    """Split "type:payload" into (type, payload); type is None for plain words."""
    for prefix in TYPED_PREFIXES:
        marker = prefix + ":"
        if trigger.startswith(marker):
            return prefix, trigger[len(marker) :]
    return None, trigger


ACTION_MODIFIERS = frozenset(
    {
        "ban",
        "kick",
        "mute",
        "warn",
        "tban",
        "tmute",
        "sban",
        "skick",
        "smute",
        "swarn",
    }
)


def parse_action_modifier(text: str) -> tuple[str, str, str]:
    """Strip a trailing ``{ban}`` / ``{tban 2w}`` from a reason.

    Returns (reason, action, value). An unrecognised modifier is kept in the
    reason, so a typo cannot silently remove text from a stored trigger.
    """
    text = text or ""
    match = re.search(r"\s*\{([^{}]+)\}\s*$", text)
    if not match:
        return text.strip(), "", ""
    parts = match.group(1).split()
    action = parts[0].lower() if parts else ""
    if action not in ACTION_MODIFIERS:
        return text.strip(), "", ""
    return text[: match.start()].strip(), action, " ".join(parts[1:])


def _split_on_commas(text: str) -> list[str]:
    """Split comma-separated items, keeping quoted phrases as one item."""
    items = []
    buffer = []
    quote = None
    for char in text:
        if quote:
            if char == quote:
                quote = None
            else:
                buffer.append(char)
        elif char in ('"', "'"):
            quote = char
        elif char == ",":
            items.append("".join(buffer).strip())
            buffer = []
        else:
            buffer.append(char)
    items.append("".join(buffer).strip())
    return [item for item in items if item]


def parse_trigger_list(text: str) -> tuple[list[str], str]:
    """Parse ``(a, b, "c d") reason`` into items and the trailing reason.

    Without parentheses the old single-line form is kept: the whole line is
    one item unless commas were used, and no reason is read from it.
    """
    text = (text or "").strip()
    if text.startswith("("):
        quote = None
        end = -1
        for index, char in enumerate(text):
            if quote:
                if char == quote:
                    quote = None
            elif char in ('"', "'"):
                quote = char
            elif char == ")":
                end = index
                break
        if end > 0:
            return _split_on_commas(text[1:end]), text[end + 1 :].strip()
    if "," in text:
        return _split_on_commas(text), ""
    return ([text], "") if text else ([], "")


def parse_add_arguments(text: str) -> tuple[list[str], str, str, str]:
    """Parse one add line into items, reason, action and action value."""
    items, reason = parse_trigger_list(text)
    if reason:
        reason, action, value = parse_action_modifier(reason)
    elif len(items) == 1:
        # Single-trigger form: a trailing modifier applies to that trigger,
        # everything before it stays the trigger itself.
        cleaned, action, value = parse_action_modifier(items[0])
        if action:
            items = [cleaned]
    else:
        action, value = "", ""
    return items, reason, action, value


@lru_cache(maxsize=2048)
def _normalized_text(text: str) -> str:
    return normalize_text(text)


def matches_text(trigger: str, text: str) -> bool:
    """Whether a stored trigger fires against a message body."""
    kind, payload = parse_trigger(trigger)
    target = _normalized_text(text)

    if kind is None:
        return bool(_base_pattern(payload).search(target))
    normalized_payload = _normalized_text(payload)
    if kind == "prefix":
        return target.startswith(normalized_payload)
    if kind == "exact":
        return target.strip() == normalized_payload.strip()
    if kind == "lookalike":
        # Confusable shapes catch Cyrillic lookalikes and digit substitutions
        # that a literal comparison would sail straight past.
        out = []
        for token_kind, value in _wildcard_tokens(normalize_text(payload)):
            if token_kind == "qmark":
                out.append(r"[^\s]")
            elif token_kind == "star":
                out.append(r"[^\s]*")
            elif token_kind == "any":
                out.append(r".*")
            else:
                lowered = value.lower()
                out.append(_CONFUSABLE_CLASSES.get(lowered, re.escape(value)))
        body = "".join(out)
        return bool(re.fullmatch(rf"(?<![\w]){body}(?![\w])", target))
    # name, username, file, forward, inline and the pack types are matched
    # against the message's metadata rather than its text, by the caller.
    return False


def matches_metadata(trigger: str, message: Message) -> bool:
    """Whether a name/username/file/forward/inline trigger fires."""
    kind, payload = parse_trigger(trigger)
    if kind is None:
        return False
    wanted = payload.lower().lstrip("@")

    if kind in ("name", "username"):
        user = message.from_user
        if user is None:
            return False
        value = user.first_name if kind == "name" else (user.username or "")
        return _match_pattern(payload, normalize_text(value or ""))
    if kind == "file":
        for kind_name in ("document", "video", "audio", "photo", "sticker", "voice"):
            item = getattr(message, kind_name, None)
            if item is None:
                continue
            name = getattr(item, "file_name", None)
            if name and _file_match(payload, name):
                return True
        return False
    if kind == "forward":
        forward_origin = getattr(message, "forward_origin", None)
        origin = None
        if forward_origin:
            origin = (
                getattr(forward_origin, "sender_user", None)
                or getattr(forward_origin, "chat", None)
                or getattr(forward_origin, "sender_chat", None)
            )
        if origin is None:
            return False
        identifier = str(origin.id)
        handle = (origin.username or "").lstrip("@").lower()
        return identifier == wanted.lstrip("-") or (handle and handle == wanted)
    if kind == "inline":
        via = message.via_bot
        if via is None:
            return False
        return str(via.id) == wanted or (via.username or "").lower() == wanted
    if kind in ("stickerpack", "emojipack"):
        return _pack_match(message, payload, kind)
    return False


def _match_pattern(pattern: str, value: str) -> bool:
    normalized = normalize_text(pattern)
    body = _wildcard_pattern(normalized)
    if _has_wildcard_modifier(normalized):
        return bool(re.search(body, value))
    return bool(re.search(r"(?<![\w])" + body + r"(?![\w])", value))


def _file_match(pattern: str, filename: str) -> bool:
    """Support "*.pdf" wildcards as well as an exact filename."""
    if "*" in pattern and not pattern.startswith("*"):
        prefix, _, suffix = pattern.partition("*")
        return filename.lower().startswith(
            prefix.lower()
        ) and filename.lower().endswith(suffix.lower())
    if pattern.startswith("*"):
        return filename.lower().endswith(pattern.removeprefix("*").lower())
    return filename.lower() == pattern.lower()


def _pack_match(message: Message, payload: str, kind: str) -> bool:
    """Match a sticker or custom-emoji pack by its set name or emoji id."""
    if payload.startswith("<>"):
        replied = message.reply_to_message
        if replied is None:
            return False
        message = replied
    if not payload or payload == "<>":
        return False
    wanted = payload.lower()

    sticker = getattr(message, "sticker", None)
    if sticker is not None:
        set_name = (getattr(sticker, "set_name", None) or "").lower()
        if set_name and set_name == wanted:
            return True
        emoji_id = getattr(sticker, "custom_emoji_id", None)
        if emoji_id and str(emoji_id) == payload:
            return True

    for entity in (
        *(getattr(message, "entities", None) or []),
        *(getattr(message, "caption_entities", None) or []),
    ):
        emoji_id = getattr(entity, "custom_emoji_id", None)
        if not emoji_id:
            continue
        if str(emoji_id) == payload:
            return True
    return False


@on_message(*disableable(["blacklist", "blocklist"], admin_ok=True), chained=True)
@check_admin(is_user=True)
@typing_action
async def blacklist(client, message: Message):
    chat = message.chat
    user = message.from_user
    args = message.command[1:] if len(message.command) > 1 else []

    conn = await connected(client, message, chat, user.id, need_admin=False)
    if conn:
        chat_id = conn
        chat_obj = await client.get_chat(conn)
        chat_name = chat_obj.title
    else:
        if chat.type == ChatType.PRIVATE:
            return
        chat_id = message.chat.id
        chat_name = chat.title

    filter_list = "Current blacklisted words in <b>{}</b>:\n".format(chat_name)

    all_blacklisted = sql.get_chat_blacklist(chat_id)

    if len(args) > 0 and args[0].lower() == "copy":
        for trigger in all_blacklisted:
            filter_list += "<code>{}</code>\n".format(html.escape(trigger))
    else:
        for trigger in all_blacklisted:
            filter_list += " - <code>{}</code>\n".format(html.escape(trigger))

    split_text = split_message(filter_list)
    for text in split_text:
        if filter_list == "Current blacklisted words in <b>{}</b>:\n".format(
            html.escape(chat_name),
        ):
            await send_message(
                message,
                "No blacklisted words in <b>{}</b>!".format(html.escape(chat_name)),
                parse_mode=ParseMode.HTML,
            )
            return
        await send_message(message, text, parse_mode=ParseMode.HTML)


@on_message(filters.command(["addblacklist", "addblocklist"]), chained=True)
@check_admin(is_user=True)
@typing_action
async def add_blacklist(client, message: Message):
    msg = message
    chat = message.chat
    user = message.from_user
    words = msg.text.split(None, 1)

    conn = await connected(client, message, chat, user.id)
    if conn:
        chat_id = conn
        chat_obj = await client.get_chat(conn)
        chat_name = chat_obj.title
    else:
        chat_id = message.chat.id
        if chat.type == ChatType.PRIVATE:
            return
        else:
            chat_name = chat.title

    reply = message.reply_to_message
    reply_sticker = getattr(reply, "sticker", None) if reply else None
    reply_set_name = (
        (getattr(reply_sticker, "set_name", None) or "").strip()
        if reply_sticker
        else ""
    )
    reply_emoji_id = ""
    if reply and not reply_set_name:
        for entity in (
            *(getattr(reply, "entities", None) or []),
            *(getattr(reply, "caption_entities", None) or []),
        ):
            emoji_id = getattr(entity, "custom_emoji_id", None)
            if emoji_id:
                reply_emoji_id = str(emoji_id)
                break

    command_text = message.text or message.caption or ""
    custom_emoji_ids = {}
    for entity in (
        *(message.entities or []),
        *(message.caption_entities or []),
    ):
        emoji_id = getattr(entity, "custom_emoji_id", None)
        if not emoji_id:
            continue
        key = command_text[entity.offset : entity.offset + entity.length]
        if key:
            custom_emoji_ids[key] = str(emoji_id)

    if len(words) > 1:
        text = words[1]
        to_blacklist = []
        seen = set()
        for line in text.split("\n"):
            items, reason, action, value = parse_add_arguments(line)
            for item in items:
                raw_trigger = item.strip()
                trigger = raw_trigger.lower()
                kind, payload = parse_trigger(raw_trigger)
                if trigger in {"stickerpack:<>", "emojipack:<>"} and reply_set_name:
                    trigger = f"stickerpack:{reply_set_name.lower()}"
                elif trigger in {"stickerpack:<>", "emojipack:<>"} and reply_emoji_id:
                    trigger = f"emojipack:{reply_emoji_id}"
                elif (
                    kind in ("stickerpack", "emojipack")
                    and payload
                    and payload in custom_emoji_ids
                ):
                    trigger = f"{kind}:{custom_emoji_ids[payload]}"
                if not trigger or trigger in seen:
                    continue
                seen.add(trigger)
                sql.add_to_blacklist(chat_id, trigger, reason, action, value)
                to_blacklist.append(trigger)

        if len(to_blacklist) == 1:
            await send_message(
                message,
                "Added blacklist <code>{}</code> in chat: <b>{}</b>!".format(
                    html.escape(to_blacklist[0]),
                    html.escape(chat_name),
                ),
                parse_mode=ParseMode.HTML,
            )

        else:
            await send_message(
                message,
                "Added blacklist trigger: <code>{}</code> in <b>{}</b>!".format(
                    len(to_blacklist),
                    html.escape(chat_name),
                ),
                parse_mode=ParseMode.HTML,
            )

    elif reply_set_name:
        trigger = f"stickerpack:{reply_set_name.lower()}"
        sql.add_to_blacklist(chat_id, trigger, "", "", "")
        await send_message(
            message,
            "Added blacklist <code>{}</code> in chat: <b>{}</b>!".format(
                html.escape(trigger),
                html.escape(chat_name),
            ),
            parse_mode=ParseMode.HTML,
        )
    elif reply_emoji_id:
        trigger = f"emojipack:{reply_emoji_id}"
        sql.add_to_blacklist(chat_id, trigger, "", "", "")
        await send_message(
            message,
            "Added blacklist <code>{}</code> in chat: <b>{}</b>!".format(
                html.escape(trigger),
                html.escape(chat_name),
            ),
            parse_mode=ParseMode.HTML,
        )
    else:
        await send_message(
            message,
            "Provide the words to add to the blacklist.",
        )


@on_message(filters.command(["unblacklist", "rmblocklist"]), chained=True)
@check_admin(is_user=True)
@typing_action
async def unblacklist(client, message: Message):
    msg = message
    chat = message.chat
    user = message.from_user
    words = msg.text.split(None, 1)

    conn = await connected(client, message, chat, user.id)
    if conn:
        chat_id = conn
        chat_obj = await client.get_chat(conn)
        chat_name = chat_obj.title
    else:
        chat_id = message.chat.id
        if chat.type == ChatType.PRIVATE:
            return
        else:
            chat_name = chat.title

    if len(words) > 1:
        text = words[1]
        to_unblacklist = []
        seen = set()
        for line in text.split("\n"):
            items, _reason = parse_trigger_list(line)
            for item in items:
                trigger = item.strip().lower()
                if not trigger or trigger in seen:
                    continue
                seen.add(trigger)
                to_unblacklist.append(trigger)
        successful = 0
        for trigger in to_unblacklist:
            success = sql.rm_from_blacklist(chat_id, trigger.lower())
            if success:
                successful += 1

        if len(to_unblacklist) == 1:
            if successful:
                await send_message(
                    message,
                    "Removed <code>{}</code> from blacklist in <b>{}</b>!".format(
                        html.escape(to_unblacklist[0]),
                        html.escape(chat_name),
                    ),
                    parse_mode=ParseMode.HTML,
                )
            else:
                await send_message(
                    message,
                    "That is not a blacklist trigger.",
                )

        elif successful == len(to_unblacklist):
            await send_message(
                message,
                "Removed <code>{}</code> from blacklist in <b>{}</b>!".format(
                    successful,
                    html.escape(chat_name),
                ),
                parse_mode=ParseMode.HTML,
            )

        elif not successful:
            await send_message(
                message,
                "None of those triggers exist.",
                parse_mode=ParseMode.HTML,
            )

        else:
            await send_message(
                message,
                "Removed <code>{}</code> from blacklist. {} did not exist, "
                "so were not removed.".format(
                    successful,
                    len(to_unblacklist) - successful,
                ),
                parse_mode=ParseMode.HTML,
            )
    else:
        await send_message(
            message,
            "Provide the words to remove from the blacklist.",
        )


@on_message(filters.command("rmblocklistall"), chained=True)
@loggable
@check_admin(only_owner=True)
@typing_action
async def rm_blacklist_all(client, message: Message):
    """Clear every trigger in the chat. Owner only: it is all-or-nothing."""
    chat = message.chat
    user = message.from_user

    conn = await connected(client, message, chat, user.id, need_admin=True)
    if conn:
        chat_id = conn
        chat_name = (await client.get_chat(conn)).title
    else:
        if chat.type == ChatType.PRIVATE:
            await send_message(message, "Use this command in a group, not in PM.")
            return
        chat_id = chat.id
        chat_name = chat.title

    count = await asyncio.to_thread(sql.rm_all_blacklist, chat_id)
    await send_message(
        message,
        "Removed {} blacklist triggers from <b>{}</b>!".format(
            count,
            html.escape(chat_name),
        ),
        parse_mode=ParseMode.HTML,
    )
    return (
        f"<b>{html.escape(chat.title or 'chat')}:</b>\n"
        f"#BLOCKLIST\n"
        f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
        f"Removed {count} blacklist triggers."
    )


@on_message(
    filters.command(["setblocklistreason", "resetblocklistreason"]), chained=True
)
@loggable
@check_admin(is_user=True)
@typing_action
async def set_blocklist_reason(client, message: Message):
    """Set the reason used by triggers added without their own reason."""
    chat = message.chat
    user = message.from_user
    words = message.text.split(None, 1)

    conn = await connected(client, message, chat, user.id, need_admin=True)
    if conn:
        chat_id = conn
    else:
        if chat.type == ChatType.PRIVATE:
            await send_message(message, "Use this command in a group, not in PM.")
            return
        chat_id = chat.id

    if message.command[0].lower().startswith("reset"):
        reason = ""
    elif len(words) > 1:
        reason = words[1].strip()
    else:
        await send_message(
            message,
            "Provide a reason with `/setblocklistreason <reason>`.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    await asyncio.to_thread(sql.set_default_reason, chat_id, reason)
    if reason:
        await send_message(
            message,
            "Default blocklist reason set to <code>{}</code>.".format(
                html.escape(reason),
            ),
            parse_mode=ParseMode.HTML,
        )
    else:
        await send_message(message, "Default blocklist reason reset.")
    return (
        f"<b>{html.escape(chat.title or 'chat')}:</b>\n"
        f"#BLOCKLISTREASON\n"
        f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
        f"Changed the default blocklist reason."
    )


@on_message(filters.command(["blacklistmode", "blocklistmode"]), chained=True)
@loggable
@check_admin(is_user=True)
@typing_action
async def blacklist_mode(client, message: Message):
    chat = message.chat
    user = message.from_user
    args = message.command[1:] if len(message.command) > 1 else []

    conn = await connected(client, message, chat, user.id, need_admin=True)
    if conn:
        chat = await client.get_chat(conn)
        chat_id = conn
        chat_name = chat.title
    else:
        if message.chat.type == ChatType.PRIVATE:
            await send_message(
                message,
                "Use this command in a group, not in PM.",
            )
            return ""
        chat = message.chat
        chat_id = message.chat.id
        chat_name = message.chat.title

    if args:
        if args[0].lower() in ["off", "nothing", "no"]:
            settypeblacklist = "do nothing"
            sql.set_blacklist_strength(chat_id, 0, "0")
        elif args[0].lower() in ["del", "delete"]:
            settypeblacklist = "delete blacklisted message"
            sql.set_blacklist_strength(chat_id, 1, "0")
        elif args[0].lower() == "warn":
            settypeblacklist = "warn the sender"
            sql.set_blacklist_strength(chat_id, 2, "0")
        elif args[0].lower() == "mute":
            settypeblacklist = "mute the sender"
            sql.set_blacklist_strength(chat_id, 3, "0")
        elif args[0].lower() == "kick":
            settypeblacklist = "kick the sender"
            sql.set_blacklist_strength(chat_id, 4, "0")
        elif args[0].lower() == "ban":
            settypeblacklist = "ban the sender"
            sql.set_blacklist_strength(chat_id, 5, "0")
        elif args[0].lower() == "tban":
            if len(args) == 1:
                teks = """It looks like you are trying to set a temporary blacklist value, but have not specified a time; use `/blacklistmode tban <timevalue>`.
                                          Examples of time values: 4m = 4 minutes, 3h = 3 hours, 6d = 6 days, 5w = 5 weeks."""
                await send_message(
                    message,
                    teks,
                    parse_mode=ParseMode.MARKDOWN,
                )
                return ""
            settypeblacklist = "temporarily ban for {}".format(args[1])
            sql.set_blacklist_strength(chat_id, 6, str(args[1]))
        elif args[0].lower() == "tmute":
            if len(args) == 1:
                teks = """It looks like you are trying to set a temporary blacklist value, but have not specified a time; use `/blacklistmode tmute <timevalue>`.
                                          Examples of time values: 4m = 4 minutes, 3h = 3 hours, 6d = 6 days, 5w = 5 weeks."""
                await send_message(
                    message,
                    teks,
                    parse_mode=ParseMode.MARKDOWN,
                )
                return ""
            settypeblacklist = "temporarily mute for {}".format(args[1])
            sql.set_blacklist_strength(chat_id, 7, str(args[1]))
        else:
            await send_message(
                message,
                "Valid modes: off, del, warn, ban, kick, mute, tban, tmute.",
            )
            return ""
        if conn:
            text = "Changed blacklist mode: `{}` in *{}*!".format(
                settypeblacklist,
                chat_name,
            )
        else:
            text = "Changed blacklist mode: `{}`!".format(settypeblacklist)
        await send_message(
            message,
            text,
            parse_mode=ParseMode.MARKDOWN,
        )
        return (
            f"<b>{html.escape(chat.title)}:</b>\n"
            f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
            f"Changed the blacklist mode. Will {settypeblacklist}."
        )
    else:
        getmode, getvalue = sql.get_blacklist_setting(chat.id)
        if getmode == 0:
            settypeblacklist = "do nothing"
        elif getmode == 1:
            settypeblacklist = "delete"
        elif getmode == 2:
            settypeblacklist = "warn"
        elif getmode == 3:
            settypeblacklist = "mute"
        elif getmode == 4:
            settypeblacklist = "kick"
        elif getmode == 5:
            settypeblacklist = "ban"
        elif getmode == 6:
            settypeblacklist = "temporarily ban for {}".format(getvalue)
        elif getmode == 7:
            settypeblacklist = "temporarily mute for {}".format(getvalue)
        if conn:
            text = "Current blacklist mode: *{}* in *{}*.".format(
                settypeblacklist,
                chat_name,
            )
        else:
            text = "Current blacklist mode: *{}*.".format(settypeblacklist)
        await send_message(
            message,
            text,
            parse_mode=ParseMode.MARKDOWN,
        )
    return ""


# blacklist_type -> the mode name shown to admins
_BL_MODE_NAMES = {3: "mute", 4: "kick", 5: "ban", 6: "tban", 7: "tmute"}


@on_message(filters.command("silentactions"), chained=True)
@check_admin(only_owner=True)
@typing_action
async def silent_actions(client, message: Message):
    """Owner-only switch for quietly applying blacklist and antiflood actions.

    Enabling only arms the feature; each mode still has to be marked silent
    separately, so a stray change cannot silence every punishment at once.
    """
    chat = message.chat
    user = message.from_user
    args = message.command[1:] if len(message.command) > 1 else []

    conn = await connected(client, message, chat, user.id, need_admin=True)
    if conn:
        chat = await client.get_chat(conn)
        chat_id = conn
    else:
        if message.chat.type == ChatType.PRIVATE:
            await send_message(message, "Use this command in a group, not in PM.")
            return ""
        chat = message.chat
        chat_id = message.chat.id

    if not args:
        enabled = sql.get_silent_enabled(chat_id)
        modes = [
            name
            for mode, name in _BL_MODE_NAMES.items()
            if sql.is_silent_type(chat_id, mode)
        ]
        await send_message(
            message,
            "Silent actions are **{}**.".format("on" if enabled else "off")
            + (f"\nSilent modes: `{', '.join(modes)}`" if modes else ""),
            parse_mode=ParseMode.MARKDOWN,
        )
        return ""

    action = args[0].lower()

    if action in ("on", "off"):
        # A log channel is the only record of what happened, so requiring one
        # is what stops a silent ban becoming invisible and untraceable.
        if not sql_log.get_chat_log_channel(chat_id):
            await send_message(
                message,
                "Set a log channel first, or silent actions would leave no record.",
            )
            return ""
        wanted = action == "on"
        sql.set_silent_enabled(chat_id, wanted)
        await send_message(
            message,
            "Silent actions are now **{}**.".format("on" if wanted else "off"),
            parse_mode=ParseMode.MARKDOWN,
        )
        return (
            f"<b>{html.escape(chat.title)}:</b>\n"
            f"#SILENTACTIONS\n"
            f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
            f"Has turned silent actions <b>{'on' if wanted else 'off'}</b>."
        )

    modes = {"smute": 3, "skick": 4, "sban": 5}
    if action in modes:
        mode = modes[action]
        if not sql.get_silent_enabled(chat_id):
            await send_message(
                message, "Turn silent actions on first with `/silentactions on`."
            )
            return ""
        sql.set_silent_type(chat_id, mode, True)
        await send_message(
            message,
            f"Blocklist {action[1:]} actions are silent.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return (
            f"<b>{html.escape(chat.title)}:</b>\n"
            f"#SILENTACTIONS\n"
            f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
            f"Has made <b>{action[1:]}</b> a silent action."
        )

    if action.startswith("nos"):
        wanted_mode = modes.get(action[2:])
        if wanted_mode and sql.get_silent_enabled(chat_id):
            sql.set_silent_type(chat_id, wanted_mode, False)
            await send_message(
                message,
                f"Blocklist {action[3:]} actions are no longer silent.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return ""
        if wanted_mode:
            await send_message(message, "That mode is not set to silent.")
            return ""

    await send_message(
        message,
        "Use `/silentactions on|off`, or `/silentactions sban|skick|smute`.",
    )
    return ""


@on_message(filters.command("blocklistdelete"), chained=True)
@check_admin(is_user=True)
@typing_action
async def blocklist_delete(client, message: Message):
    """Toggle whether a matched message is deleted, separately from the action."""
    chat = message.chat
    user = message.from_user
    args = message.command[1:] if len(message.command) > 1 else []

    conn = await connected(client, message, chat, user.id, need_admin=True)
    if conn:
        chat = await client.get_chat(conn)
        chat_id = conn
    else:
        if message.chat.type == ChatType.PRIVATE:
            await send_message(message, "Use this command in a group, not in PM.")
            return ""
        chat = message.chat
        chat_id = message.chat.id

    if not args:
        await send_message(
            message,
            "Deleting blacklisted messages is currently **{}**.".format(
                "on" if sql.get_delete_message(chat_id) else "off"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
        return ""

    if args[0].lower() in ("on", "yes", "true", "1"):
        enabled = True
    elif args[0].lower() in ("off", "no", "false", "0"):
        enabled = False
    else:
        await send_message(message, "Please enter `on` or `off`.")
        return ""

    sql.set_delete_message(chat_id, enabled)
    await send_message(
        message,
        "Deleting blacklisted messages is now **{}**.".format(
            "on" if enabled else "off"
        ),
        parse_mode=ParseMode.MARKDOWN,
    )
    return (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#BLACKLISTDELETE\n"
        f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
        f"Has turned blacklisted message deletion <b>{'on' if enabled else 'off'}</b>."
    )


class _QuietMessage:
    """Stand-in for extract_time, which only needs somewhere to report errors.

    A silent action has no message to reply to, so parse failures are dropped
    rather than sent to the group.
    """

    async def reply(self, *_args, **_kwargs):
        return None

    async def reply_text(self, *_args, **_kwargs):
        return None


async def _silent_action(client, chat, user, getmode, value, trigger) -> None:
    """Apply a blacklist punishment without announcing it in the chat."""
    try:
        if getmode == 3:
            await client.restrict_chat_member(
                chat.id,
                user.id,
                permissions=ChatPermissions(can_send_messages=False),
            )
        elif getmode == 4:
            await client.unban_chat_member(chat.id, user.id)
        elif getmode == 5:
            await client.ban_chat_member(chat.id, user.id)
        elif getmode == 6:
            bantime = await extract_time(_QuietMessage(), value)
            if not bantime:
                return
            ban_until = datetime.fromtimestamp(bantime, timezone.utc)
            await client.ban_chat_member(chat.id, user.id, until_date=ban_until)
        elif getmode == 7:
            mutetime = await extract_time(_QuietMessage(), value)
            if not mutetime:
                return
            mute_until = datetime.fromtimestamp(mutetime, timezone.utc)
            await client.restrict_chat_member(
                chat.id,
                user.id,
                until_date=mute_until,
                permissions=ChatPermissions(can_send_messages=False),
            )
    except RPCError:
        LOGGER.exception("Silent blacklist action failed in %s", chat.id)


def _trigger_action_info(chat_id, trigger):
    """Read a trigger's stored reason/action, tolerating a missing helper."""
    try:
        info = sql.get_trigger_action(chat_id, trigger)
    except Exception:
        info = None
    if not isinstance(info, (tuple, list)) or len(info) != 3:
        return ("", "", "")
    return tuple(info)


@on_message(
    GROUPS & (filters.text | filters.caption | filters.sticker | filters.photo),
    chained=True,
)
async def del_blacklist(client, message: Message):
    chat = message.chat
    user = message.from_user
    if not user or await is_user_admin(chat, user.id):
        return
    chat_filters = sql.get_chat_blacklist(chat.id)
    if not chat_filters:
        return

    to_match = await extract_text(message)
    if not to_match:
        return

    for trigger in chat_filters:
        kind, _payload = parse_trigger(trigger)
        if kind in (
            "name",
            "username",
            "file",
            "forward",
            "inline",
            "stickerpack",
            "emojipack",
        ):
            hit = matches_metadata(trigger, message)
        else:
            hit = matches_text(trigger, to_match)
        if hit:
            if await asyncio.to_thread(is_approved, chat.id, user.id):
                return
            getmode, value = sql.get_blacklist_setting(chat.id)
            stored_reason, trigger_action, trigger_value = _trigger_action_info(
                chat.id, trigger
            )
            reason = stored_reason or await asyncio.to_thread(
                sql.get_default_reason, chat.id
            )
            reason_text = f" Reason: {html.escape(reason)}" if reason else ""
            per_trigger_silent = False
            if trigger_action:
                action_modes = {
                    "warn": 2,
                    "mute": 3,
                    "kick": 4,
                    "ban": 5,
                    "tban": 6,
                    "tmute": 7,
                }
                base_action = (
                    trigger_action[1:]
                    if trigger_action.startswith("s")
                    else trigger_action
                )
                if base_action in action_modes:
                    getmode = action_modes[base_action]
                    value = trigger_value or value
                    per_trigger_silent = trigger_action.startswith("s")
            try:
                # /blocklistdelete controls the message separately from the
                # action, so an admin can ban without the text being removed.
                if (
                    await asyncio.to_thread(sql.get_delete_message, chat.id)
                    and getmode != 0
                ):
                    try:
                        await message.delete()
                    except RPCError:
                        pass

                if getmode == 0:
                    return
                elif sql.is_silent_type(chat.id, getmode) or per_trigger_silent:
                    # Silent mode still logs to the channel, so the group
                    # stays quiet without admins losing the audit trail.
                    if getmode == 2:
                        await warn(
                            user,
                            chat,
                            reason or f"Using blacklisted trigger: {trigger}",
                            message,
                            None,
                            silent=True,
                        )
                    elif getmode in (3, 4, 5, 6, 7):
                        await _silent_action(
                            client, chat, user, getmode, value, trigger
                        )
                    return
                elif getmode == 1:
                    try:
                        await message.delete()
                    except RPCError:
                        pass
                elif getmode == 2:
                    try:
                        await message.delete()
                    except RPCError:
                        pass
                    await warn(
                        user,
                        chat,
                        reason or ("Using blacklisted trigger: {}".format(trigger)),
                        message,
                        user,
                    )
                    return
                elif getmode == 3:
                    await message.delete()
                    await client.restrict_chat_member(
                        chat.id,
                        user.id,
                        permissions=ChatPermissions(can_send_messages=False),
                    )
                    await client.send_message(
                        chat.id,
                        f"Muted {html.escape(user.first_name)} for using a blacklisted word: {html.escape(trigger)}!"
                        + reason_text,
                        message_thread_id=(
                            message.message_thread_id if chat.is_forum else None
                        ),
                    )
                    return
                elif getmode == 4:
                    await message.delete()
                    await client.unban_chat_member(chat.id, user.id)
                    await client.send_message(
                        chat.id,
                        f"Kicked {html.escape(user.first_name)} for using a blacklisted word: {html.escape(trigger)}!"
                        + reason_text,
                        message_thread_id=(
                            message.message_thread_id if chat.is_forum else None
                        ),
                    )
                    return
                elif getmode == 5:
                    await message.delete()
                    await client.ban_chat_member(chat.id, user.id)
                    await client.send_message(
                        chat.id,
                        f"Banned {html.escape(user.first_name)} for using a blacklisted word: {html.escape(trigger)}"
                        + reason_text,
                        message_thread_id=(
                            message.message_thread_id if chat.is_forum else None
                        ),
                    )
                    return
                elif getmode == 6:
                    await message.delete()
                    bantime = await extract_time(message, value)
                    if not bantime:
                        return
                    ban_until = datetime.fromtimestamp(bantime, timezone.utc)
                    await client.ban_chat_member(chat.id, user.id, until_date=ban_until)
                    await client.send_message(
                        chat.id,
                        f"Banned {html.escape(user.first_name)} until '{html.escape(value)}' for using a blacklisted word: {html.escape(trigger)}!"
                        + reason_text,
                        message_thread_id=(
                            message.message_thread_id if chat.is_forum else None
                        ),
                    )
                    return
                elif getmode == 7:
                    await message.delete()
                    mutetime = await extract_time(message, value)
                    if not mutetime:
                        return
                    mute_until = datetime.fromtimestamp(mutetime, timezone.utc)
                    await client.restrict_chat_member(
                        chat.id,
                        user.id,
                        until_date=mute_until,
                        permissions=ChatPermissions(can_send_messages=False),
                    )
                    await client.send_message(
                        chat.id,
                        f"Muted {html.escape(user.first_name)} until '{html.escape(value)}' for using a blacklisted word: {html.escape(trigger)}!"
                        + reason_text,
                        message_thread_id=(
                            message.message_thread_id if chat.is_forum else None
                        ),
                    )
                    return
            except RPCError as excp:
                if "message to delete not found" not in str(excp).lower():
                    LOGGER.exception("Error while deleting blacklist message.")
            break


async def __import_data__(chat_id, data, message):
    blacklist = data.get("blacklist", {})
    for trigger in blacklist:
        sql.add_to_blacklist(chat_id, trigger)


def __migrate__(old_chat_id, new_chat_id):
    sql.migrate_chat(old_chat_id, new_chat_id)


def __chat_settings__(chat_id, user_id):
    blacklisted = sql.num_blacklist_chat_filters(chat_id)
    return "There are {} blacklisted words.".format(blacklisted)


def __stats__():
    return "• {} blacklist triggers, across {} chats.".format(
        sql.num_blacklist_filters(),
        sql.num_blacklist_filter_chats(),
    )


__mod_name__ = "Blacklist"

__help__ = """
Commands:
/blacklist, /blocklist: Show the current blacklisted words.

Admin only:
/addblacklist, /addblocklist <triggers>: Add triggers to the blacklist. Each line is one trigger. A parenthesised list adds several at once: /addblocklist (hi, hey, "hey there") reason
/unblacklist, /rmblocklist <triggers>: Remove triggers. The same parenthesised list form works here.
/setblocklistreason <reason>: Set the reason used when a trigger is added without one.
/resetblocklistreason: Go back to no default reason.
/blacklistmode <off/del/warn/ban/kick/mute/tban/tmute>: Set the action for messages that contain blacklisted words.
/blocklistdelete <on/off>: Set whether a matched message is deleted. This is separate from the action above.

Owner only:
/rmblocklistall: Clear every trigger in this chat.
/silentactions <on/off>: Master switch for applying actions without announcing them. A log channel must be set first.
/silentactions sban/skick/smute: Mark a single action as silent.

Trigger modifiers:
A reason may end in {ban}, {kick}, {mute}, {warn}, {tban 2w}, {tmute 1h}, {sban}, {skick}, {smute} or {swarn}. The action applies to that trigger only; the s-prefixed ones act without a chat message.
`?` matches one character; `*` matches any run of characters.
`prefix:<trigger>` matches only at the start of a message; `exact:<trigger>` matches the whole message.
`lookalike:<trigger>` also matches visually similar words, such as `b0t` or Cyrillic spellings.
`name:<pattern>` and `username:<pattern>` match the speaker; `file:<pattern>` matches filenames, such as `*.pdf`; `forward:<id/@username>` and `inline:<id/@username>` match the origin; `stickerpack:<>` matches the pack of a replied sticker.

Sticker blacklists delete matching stickers. Admins are exempt.

Commands:
/blsticker: Show the current blacklisted stickers.

Admin only:
/addblsticker <sticker link>: Add a sticker trigger. You can also reply to a sticker.
/unblsticker <sticker link>: Remove sticker triggers. Each line is one trigger.
/rmblsticker <sticker link>: Same as /unblsticker.
/blstickermode <delete/ban/tban/mute/tmute>: Set the action for users who send blacklisted stickers.

A <sticker link> can be https://t.me/addstickers/<sticker>, a sticker name, or a reply to a sticker message.
"""
