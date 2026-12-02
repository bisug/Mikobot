import asyncio

from pyrogram import filters
from pyrogram.types import Message, ReplyParameters

from Database.sql.sangmata_sql import (
    add_userdata,
    get_userdata,
    is_sangmata_on,
    sangmata_off,
    sangmata_on,
)
from Mikobot import app
from Mikobot.events import on_message
from Mikobot.utils.can_restrict import can_restrict
from Mikobot.utils.cmdprefix import PREFIX_HANDLER


@on_message(
    filters.group & ~filters.bot & ~filters.via_bot,
    chained=True,
)
async def cek_mataa(_, ctx: Message):
    if ctx.sender_chat or not is_sangmata_on(ctx.chat.id):
        return
    data = await asyncio.to_thread(get_userdata, ctx.from_user.id)
    if not data:
        await asyncio.to_thread(
            add_userdata,
            ctx.from_user.id,
            ctx.from_user.username,
            ctx.from_user.first_name,
            ctx.from_user.last_name,
        )
        return
    usernamebefore, first_name, lastname_before = data
    msg = ""
    changed = False
    if (
        usernamebefore != ctx.from_user.username
        or first_name != ctx.from_user.first_name
        or lastname_before != ctx.from_user.last_name
    ):
        msg += f"<b>Imposter</b>\n\nUser: {ctx.from_user.mention} [<code>{ctx.from_user.id}</code>]\n"
    if usernamebefore != ctx.from_user.username:
        usernamebefore = (
            f"@{usernamebefore}" if usernamebefore else "<code>No Username</code>"
        )
        usernameafter = (
            f"@{ctx.from_user.username}"
            if ctx.from_user.username
            else "<code>No Username</code>"
        )
        msg += f"✨ Changed username from {usernamebefore} ➡️ {usernameafter}.\n"
        changed = True
    if first_name != ctx.from_user.first_name:
        msg += (
            f"✨ Changed first name from {first_name} ➡️ {ctx.from_user.first_name}.\n"
        )
        changed = True
    if lastname_before != ctx.from_user.last_name:
        lastname_before = lastname_before or "<code>No Last Name</code>"
        lastname_after = ctx.from_user.last_name or "<code>No Last Name</code>"
        msg += f"✨ Changed last name from {lastname_before} ➡️ {lastname_after}.\n"
        changed = True
    if changed:
        await asyncio.to_thread(
            add_userdata,
            ctx.from_user.id,
            ctx.from_user.username,
            ctx.from_user.first_name,
            ctx.from_user.last_name,
        )
    if msg != "":
        # Kurigram's ctx.reply() always quotes; an empty ReplyParameters is
        # how it is told not to.
        await app.send_message(
            chat_id=ctx.chat.id,
            message_thread_id=getattr(ctx, "message_thread_id", None),
            text=msg,
            reply_parameters=ReplyParameters(),
        )


@on_message(
    filters.group
    & filters.command("imposter", PREFIX_HANDLER)
    & ~filters.bot
    & ~filters.via_bot
)
@can_restrict
async def set_mataa(_, ctx: Message):
    if len(ctx.command) == 1:
        return await ctx.reply(
            f"Use <code>/{ctx.command[0]} on</code>, to enable Mikomata. If you want to disable it, you can use the off parameter."
        )
    if ctx.command[1] == "on":
        cekset = is_sangmata_on(ctx.chat.id)
        if cekset:
            await ctx.reply("Mikomata already enabled in your groups.")
        else:
            sangmata_on(ctx.chat.id)
            await ctx.reply("Mikomata enabled in your groups.")
    elif ctx.command[1] == "off":
        cekset = is_sangmata_on(ctx.chat.id)
        if not cekset:
            await ctx.reply("Mikomata already disabled in your groups.")
        else:
            sangmata_off(ctx.chat.id)
            await ctx.reply("Mikomata disabled in your groups.")
    else:
        await ctx.reply("Unknown parameter, use only on/off.")


__help__ = """
Imposter tracks name and username changes.

/imposter: Show name and username changes.

/imposter on: Enable name-change tracking.

/imposter off: Disable name-change tracking.
"""

__mod_name__ = "Imposter"
