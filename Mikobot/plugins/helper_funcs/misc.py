from html import escape
from math import ceil

from pyrogram.enums import ButtonStyle, ParseMode
from pyrogram.errors import RPCError
from pyrogram.types import InlineKeyboardButton

import Mikobot
from Mikobot import NO_LOAD
from Mikobot.utils.consts import MessageLimit


class EqInlineKeyboardButton(InlineKeyboardButton):
    def __eq__(self, other):
        if not isinstance(other, InlineKeyboardButton):
            return NotImplemented
        return self.text == other.text

    def __lt__(self, other):
        return self.text < other.text

    def __gt__(self, other):
        return self.text > other.text


def split_message(msg: str) -> list[str]:
    if len(msg) < MessageLimit.MAX_TEXT_LENGTH:
        return [msg]

    small_msg = ""
    result = []
    lines = msg.splitlines(True)
    for line in lines:
        while len(line) >= MessageLimit.MAX_TEXT_LENGTH:
            if small_msg:
                result.append(small_msg)
                small_msg = ""
            result.append(line[: MessageLimit.MAX_TEXT_LENGTH])
            line = line[MessageLimit.MAX_TEXT_LENGTH :]
        if len(small_msg) + len(line) < MessageLimit.MAX_TEXT_LENGTH:
            small_msg += line
        elif small_msg:
            result.append(small_msg)
            small_msg = line
        else:
            small_msg = line
    if small_msg:
        result.append(small_msg)
    return result or [""]


def paginate_modules(page_n: int, module_dict: dict, prefix, chat=None) -> list:
    modules = sorted(
        EqInlineKeyboardButton(
            text=x.__mod_name__,
            callback_data=(
                f"{prefix}_module({chat},{x.__mod_name__.lower()})"
                if chat
                else f"{prefix}_module({x.__mod_name__.lower()})"
            ),
            style=ButtonStyle.PRIMARY,
        )
        for x in module_dict.values()
    )

    pairs = [modules[i * 3 : (i + 1) * 3] for i in range((len(modules) + 3 - 1) // 3)]

    # ceil(0/6) is 0, so a module dict with nothing in it made the modulo below
    # a ZeroDivisionError. Only the single-row path is reachable with no
    # modules, so one page is enough to keep the back button.
    max_num_pages = max(ceil(len(pairs) / 6), 1)
    modulo_page = page_n % max_num_pages

    # can only have a certain amount of buttons side by side
    if len(pairs) > 3:
        pairs = pairs[modulo_page * 6 : 6 * (modulo_page + 1)] + [
            (
                EqInlineKeyboardButton(
                    text="◁",
                    callback_data="{}_prev({})".format(prefix, modulo_page),
                    style=ButtonStyle.PRIMARY,
                ),
                EqInlineKeyboardButton(
                    text="» 𝘽𝘼𝘾𝙆 «",
                    callback_data="extra_command_handler",
                    style=ButtonStyle.PRIMARY,
                ),
                EqInlineKeyboardButton(
                    text="▷",
                    callback_data="{}_next({})".format(prefix, modulo_page),
                    style=ButtonStyle.PRIMARY,
                ),
            )
        ]

    else:
        pairs += [
            [
                EqInlineKeyboardButton(
                    text="⇦ 𝘽𝘼𝘾𝙆", callback_data="Miko_back", style=ButtonStyle.PRIMARY
                )
            ]
        ]

    return pairs


async def send_to_list(
    client, send_to: list, message: str, markdown=False, html=False
) -> None:
    if html and markdown:
        raise Exception("Can only send with either markdown or HTML!")
    for user_id in set(send_to):
        try:
            if markdown:
                await client.send_message(
                    user_id, message, parse_mode=ParseMode.MARKDOWN
                )
            elif html:
                await client.send_message(user_id, message, parse_mode=ParseMode.HTML)
            else:
                await client.send_message(user_id, message)
        except RPCError:
            pass  # ignore users who fail


_BUTTON_STYLES = {
    "default": ButtonStyle.DEFAULT,
    "primary": ButtonStyle.PRIMARY,
    "success": ButtonStyle.SUCCESS,
    "danger": ButtonStyle.DANGER,
}


def _resolve_button_style(btn) -> ButtonStyle:
    raw_style = getattr(btn, "style", None)
    if isinstance(raw_style, ButtonStyle):
        return raw_style
    if isinstance(raw_style, str):
        return _BUTTON_STYLES.get(raw_style.lower(), ButtonStyle.PRIMARY)
    return ButtonStyle.PRIMARY


def build_keyboard(buttons):
    keyb = []
    for btn in buttons:
        style = _resolve_button_style(btn)
        if btn.same_line and keyb:
            keyb[-1].append(
                InlineKeyboardButton(text=btn.name, url=btn.url, style=style)
            )
        else:
            keyb.append([InlineKeyboardButton(text=btn.name, url=btn.url, style=style)])

    return keyb


def revert_buttons(buttons):
    parts = []
    for btn in buttons:
        style = getattr(btn, "style", None)
        scheme = f"buttonurl#{style}://" if style else "buttonurl://"
        same = ":same" if btn.same_line else ""
        parts.append(f"\n[{btn.name}]({scheme}{btn.url}{same})")
    return "".join(parts)


def build_keyboard_parser(chat_id, buttons):
    for btn in buttons:
        if btn.url == "{rules}":
            btn.url = f"http://t.me/{Mikobot.BOT_USERNAME}?start={chat_id}"
    return build_keyboard(buttons)


def is_module_loaded(name):
    return name not in NO_LOAD


def mention_username(username: str, name: str) -> str:
    """
    Args:
        username (:obj:`str`): The username of the chat to mention.
        name (:obj:`str`): The name shown for the mention.

    Returns:
        :obj:`str`: The inline mention for the user as HTML.
    """
    return f'<a href="t.me/{username}">{escape(name)}</a>'
