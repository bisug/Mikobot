import time

from pyrogram import filters
from pyrogram.enums import ParseMode
from pyrogram.errors import RPCError
from pyrogram.types import Message, RichTextCode

from Mikobot import RICH_MESSAGES, StartTime
from Mikobot.events import on_message
from Mikobot.plugins.helper_funcs.alternate import (
    edit_ephemeral_or_reply,
    send_ephemeral,
)
from Mikobot.plugins.helper_funcs.chat_status import check_admin
from Mikobot.utils.ephemeral import opt_int
from Mikobot.utils.human_read import get_readable_time
from Mikobot.utils.rich import build_rich_card


@on_message(filters.command("ping"), chained=True)
@check_admin(only_dev=True)
async def ping(client, message: Message):
    start_time = time.time()
    sent = await send_ephemeral(message, "Pinging.", client=client)
    end_time = time.time()
    telegram_ping = f"{round((end_time - start_time) * 1000, 3)} ms"
    uptime = get_readable_time((time.time() - StartTime))
    uid = opt_int(getattr(message, "from_user", None), "id")

    rich_card = build_rich_card(
        "🏓 Pong",
        rows=[
            ("Latency", RichTextCode(telegram_ping)),
            ("Uptime", RichTextCode(uptime)),
        ],
    )
    if RICH_MESSAGES:
        try:
            await edit_ephemeral_or_reply(
                sent,
                rich_message=rich_card,
                client=client,
                receiver_user_id=uid,
            )
            return
        except RPCError, TypeError, AttributeError:
            pass

    await edit_ephemeral_or_reply(
        sent,
        "<b>Pong</b>\n\n"
        f"<b>Time taken:</b> <code>{telegram_ping}</code>\n"
        f"<b>Uptime:</b> <code>{uptime}</code>",
        client=client,
        receiver_user_id=uid,
        parse_mode=ParseMode.HTML,
    )


__mod_name__ = "Ping"
__command_list__ = ["ping"]
