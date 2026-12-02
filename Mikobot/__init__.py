# https://github.com/bisug/Mikobot
# https://github.com/Team-ProjectCodeX

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from html import escape
from pathlib import Path
from random import choice

from pyrogram import Client
from pyrogram.enums import ParseMode
from pyrogram.errors import RPCError
from pyrogram.utils import loops

from Mikobot.config import (  # noqa: F401
    ACTIVITY_LOG,
    ALLOW_CHATS,
    ALLOW_EXCL,
    API_HASH,
    API_ID,
    BAN_STICKER,
    BL_CHATS,
    CONFIG_DEMONS,
    CONFIG_SUDOS,
    CONFIG_TIGERS,
    CONFIG_WOLVES,
    DB_URI,
    DEL_CMDS,
    DEMONS,
    DEV_USERS,
    DRAGONS,
    ELEVATED_USERS,
    EVENT_LOGS,
    INFOPIC,
    LOAD,
    MESSAGE_DUMP,
    NO_LOAD,
    OWNER_ID,
    RICH_MESSAGES,
    STRICT_GBAN,
    SUPPORT_CHAT,
    SUPPORT_ID,
    SUPPORT_STAFF,
    TEMP_DOWNLOAD_DIRECTORY,
    TIGERS,
    TOKEN,
    WOLVES,
    WORKERS,
    env_bool,
    env_int,
)
from Mikobot.logger import LOGGER, RedactingFormatter  # noqa: F401
from Mikobot.utils.parser import install_smart_parser
from Mikobot.utils.persistence import open_store

if not hasattr(RPCError, "message"):
    # Kurigram 2.2.27 split ``value`` into the error's parameter: FloodWait(42)
    # carries 42 there, so reading it first turned an error message into "42".
    # str(self) keeps the error id and the human-readable text together.
    RPCError.message = property(lambda self: str(self))

_orig_resolve_peer = Client.resolve_peer


async def _safe_resolve_peer(self, peer_id):
    if isinstance(peer_id, str):
        cleaned = peer_id.strip()
        # Convert numeric string IDs to int so Kurigram does not mistake them
        # for phone numbers and attempt contacts.ResolvePhone (invalid for bots).
        if (cleaned.startswith("-") and cleaned[1:].isdigit()) or cleaned.isdigit():
            try:
                peer_id = int(cleaned)
            except ValueError:
                pass
    return await _orig_resolve_peer(self, peer_id)


Client.resolve_peer = _safe_resolve_peer


StartTime = time.time()


def _create_event_loop():
    """Let Kurigram pick uvloop when present, otherwise the stock loop.

    The loop is built here and driven by __main__, so the policy has to be
    applied at construction. Kurigram owns the import guard for uvloop.
    """
    loop = loops.new_event_loop()
    asyncio.set_event_loop(loop)
    return loop


loop = _create_event_loop()
executor = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="AsyncioWorker")
loop.set_default_executor(executor)

# The kurigram client is the only Telegram client: it speaks MTProto, so the
# bot has no Bot API dependency. Outbound HTTP uses the shared client in
# Mikobot.state; handlers are registered through Mikobot.events.

_persistence_dir = Path(__file__).resolve().parent.parent
_persistence_file = _persistence_dir / "persistence.pickle"
_legacy_persistence = _persistence_dir / "ptb_persistence.pickle"
store = open_store(
    _legacy_persistence
    if _legacy_persistence.exists() and not _persistence_file.exists()
    else _persistence_file
)
chat_data = store.chat_data
user_data = store.user_data

ALIVE_IMG = [
    "https://telegra.ph/file/40b93b46642124605e678.jpg",
    "https://telegra.ph/file/01a2e0cd1b9d03808c546.jpg",
    "https://telegra.ph/file/ed4385c26dcf6de70543f.jpg",
    "https://telegra.ph/file/33a8d97739a2a4f81ddde.jpg",
    "https://telegra.ph/file/cce9038f6a9b88eb409b5.jpg",
    "https://telegra.ph/file/262c86393730a609cdade.jpg",
    "https://telegra.ph/file/33a8d97739a2a4f81ddde.jpg",
]


async def send_booting_message():
    try:
        await app.send_photo(
            chat_id=SUPPORT_ID,
            photo=str(choice(ALIVE_IMG)),
            caption=alive_msg(),
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        LOGGER.warning(
            "Unable to send the startup message to the configured support chat",
            exc_info=True,
        )


# The identity is resolved on first use rather than at import. Importing Mikobot
# must not need the network: a dropped connection to api.telegram.org used to
# take the whole test suite down. Plugins read BOT_ID/BOT_NAME/BOT_USERNAME as
# module attributes, so PEP 562 __getattr__ keeps `from Mikobot import BOT_NAME`
# working while the fetch happens once, later, and a failure degrades to
# placeholders instead of crashing the import.
_BOT_INFO = None


def fetch_bot_info():
    """Resolve the bot's identity from the running client.

    kurigram learns who it is while it starts, so there is no API call to
    make here: the client carries the identity, and it is only there once the
    client has started. Placeholders are returned before that, and they are
    deliberately not cached: BOT_ID=0 makes the admin check pass for nobody
    and writes a junk row for user 0, so a bot that has not started yet must
    not lock the process into a bogus identity.
    """
    global _BOT_INFO
    if _BOT_INFO is not None:
        return _BOT_INFO
    me = getattr(app, "me", None)
    if me is None:
        return (0, "Bot", "")
    LOGGER.info("Getting bot information")
    _BOT_INFO = (me.id, me.first_name, me.username)
    return _BOT_INFO


def __getattr__(name):
    if name == "BOT_ID":
        return fetch_bot_info()[0]
    if name == "BOT_NAME":
        return fetch_bot_info()[1]
    if name == "BOT_USERNAME":
        return fetch_bot_info()[2]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def alive_msg() -> str:
    bot_id, bot_name, bot_username = fetch_bot_info()
    return f"""
💫 <b>{escape(bot_name)}</b> (<code>@{escape(bot_username)}</code>) is starting.
<b>Bot ID:</b> <code>{bot_id}</code>

⏳ <i>Please wait for startup to complete. If commands do not work, check the logs.</i>
"""


app = Client(
    "bot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=TOKEN,
    workers=WORKERS,
)
install_smart_parser(app)
