# SOURCE https://github.com/Team-ProjectCodeX
# CREATED BY https://t.me/O_okarma
# PROVIDED BY https://t.me/ProjectCodeX

import asyncio

from pyrogram import filters

from Database.sql.toggle_sql import is_nekomode_on, nekomode_off, nekomode_on
from Mikobot.events import on_message
from Mikobot.state import state

# api.waifu.pics stopped resolving and took all 31 commands with it. nekos.life
# serves the same category names, so the ten that still work are fetched from there; the other twenty return HTTP 500.
url_sfw = "https://nekos.life/api/v2/img/"

allowed_commands = [
    "waifu",
    "neko",
    "cuddle",
    "hug",
    "kiss",
    "pat",
    "smug",
    "spank",
    "slap",
    "tickle",
]


@on_message(filters.regex(r"^/wallpaper(?:@\S+)?$"))
async def wallpaper(_, event):
    chat_id = event.chat.id
    nekomode_status = is_nekomode_on(chat_id)
    if nekomode_status:
        import nekos

        target = "wallpaper"
        try:
            img_url = await asyncio.to_thread(nekos.img, target)
        except Exception:
            await event.reply(
                "The neko service is unavailable. Please try again later."
            )
            return
        # Sending is guarded separately: Telegram can refuse an oversized or
        # undecodable image even after the service returns it.
        try:
            await event.reply_photo(img_url)
        except Exception:
            await event.reply(
                "The wallpaper could not be sent. Please try again later."
            )


@on_message(filters.regex(r"^/nekomode on(?:@\S+)?$"))
async def enable_nekomode(_, event):
    chat_id = event.chat.id
    nekomode_on(chat_id)
    await event.reply("Nekomode has been enabled.")


@on_message(filters.regex(r"^/nekomode off(?:@\S+)?$"))
async def disable_nekomode(_, event):
    chat_id = event.chat.id
    nekomode_off(chat_id)
    await event.reply("Nekomode has been disabled.")


@on_message(filters.regex(r"^/(?:{})(?:@\S+)?$".format("|".join(allowed_commands))))
async def nekomode_commands(_, event):
    chat_id = event.chat.id
    nekomode_status = is_nekomode_on(chat_id)
    if nekomode_status:
        target = event.text.split()[0].split("@", 1)[0][1:].lower()
        if target in allowed_commands:
            url = f"{url_sfw}{target}"

            try:
                response = await state.get(url, timeout=10)
                response.raise_for_status()
                media_url = response.json().get("url")
                if not isinstance(media_url, str) or not media_url.startswith("http"):
                    raise ValueError("The neko service returned an invalid response.")
            except Exception:
                await event.reply(
                    "The neko service is unavailable. Please try again later."
                )
                return

            # Most categories return a gif, but spank and neko often return a
            # still image, so sending everything as an animation fails on upload.
            if media_url.lower().endswith((".gif", ".mp4")):
                await event.reply_animation(media_url)
            else:
                await event.reply_photo(media_url)


__help__ = """
Sends GIFs and images.

/nekomode on: Enable neko mode.
/nekomode off: Disable neko mode.

/waifu: Send a random waifu image.
/neko: Send a random neko image.
/wallpaper: Send a random wallpaper.
/tickle: Send a random tickle GIF.
/kiss: Send a random kissing GIF.
/cuddle: Send a random cuddle GIF.
/smug: Send a random smug GIF.
/slap: Send a random slap GIF.
/hug: Send a random hug GIF.
/pat: Send a random pat GIF.
/spank: Send a random spank image.
"""

__mod_name__ = "Nekomode"
