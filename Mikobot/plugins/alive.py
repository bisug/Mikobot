# SOURCE https://github.com/Team-ProjectCodeX
# CREATED BY https://t.me/O_okarma
# PROVIDED BY https://t.me/ProjectCodeX

import random
from sys import version_info

import pyrogram
from pyrogram import filters
from pyrogram.enums import ButtonStyle
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

import Mikobot
from Mikobot.events import on_message

ALIVE_ANIMATION = [
    "https://telegra.ph//file/f9e2b9cdd9324fc39970a.mp4",
    "https://telegra.ph//file/8d4d7d06efebe2f8becd0.mp4",
    "https://telegra.ph//file/c4c2759c5fc04cefd207a.mp4",
    "https://telegra.ph//file/b1fa6609b1c4807255927.mp4",
    "https://telegra.ph//file/f3c7147da6511fbe27c25.mp4",
    "https://telegra.ph//file/39071b73c02e3ff5945ca.mp4",
    "https://telegra.ph//file/8d4d7d06efebe2f8becd0.mp4",
    "https://telegra.ph//file/6efdd8e28756bc2f6e53e.mp4",
]


def _alive_btn() -> list[list[InlineKeyboardButton]]:
    return [
        [
            InlineKeyboardButton(
                text="Updates",
                url="https://t.me/Hydra_Updates",
                style=ButtonStyle.PRIMARY,
            ),
            InlineKeyboardButton(
                text="Support",
                url="https://t.me/hydraXsupport",
                style=ButtonStyle.PRIMARY,
            ),
        ],
        [
            InlineKeyboardButton(
                text="Add me",
                url=f"https://t.me/{Mikobot.BOT_USERNAME}?startgroup=true",
                style=ButtonStyle.PRIMARY,
            ),
        ],
    ]


def _crypto_backend_name() -> str:
    """The MTProto crypto backend in use.

    Kurigram picks the first importable of kuricrypt and tgcrypto and
    falls back to pyaes, so the same order is probed here. The backend
    is named rather than versioned because kuricrypt exposes no version
    attribute.
    """
    from importlib.util import find_spec

    for module_name in ("kuricrypt", "tgcrypto"):
        try:
            if find_spec(module_name) is not None:
                return module_name
        except (ImportError, ValueError):
            continue
    return "pyaes"


@on_message(filters.command("alive"))
async def alive(client, message: Message):
    library_versions = {
        "KURIGRAM": pyrogram.__version__,
        "CRYPTO": _crypto_backend_name(),
    }

    library_versions_text = "\n".join(
        [f"{key}: `{value}`" for key, value in library_versions.items()]
    )

    caption = f"""{Mikobot.BOT_NAME}

Creator: [KARMA](https://t.me/O_oKarma)

{library_versions_text}

Python: `{version_info[0]}.{version_info[1]}.{version_info[2]}`
Bot version: `2.1 Rx`"""

    await message.reply_animation(
        random.choice(ALIVE_ANIMATION),
        caption=caption,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=_alive_btn()),
    )


__mod_name__ = "Alive"
