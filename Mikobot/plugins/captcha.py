"""CAPTCHA: mute new members until they prove they are human.

Modes, matching the documented set:
  button  press the button under the welcome message (default)
  text    pick the word matching a rendered image, answered in private
  math    answer a small arithmetic question, answered in private
  text2   as text, but the decoys are near-misses and case matters

A user is asked once per chat. Leaving and rejoining does not reset that;
being kicked does, which is how an admin re-tests the flow.

Anyone who answers wrongly is banned for a short time rather than merely
left muted, since a bot will not get it right by chance.
"""

import asyncio
import html
import io
import random
import string
import time
from datetime import datetime, timezone

from cachetools import TTLCache
from pyrogram import filters
from pyrogram.enums import ChatType, ParseMode
from pyrogram.errors import RPCError
from pyrogram.types import (
    CallbackQuery,
    ChatJoinRequest,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

import Database.sql.captcha_sql as sql
import Database.sql.rules_sql as rules_sql
import Database.sql.welcome_sql as welcome_sql
from Mikobot import app as client
from Mikobot.events import on_callback, on_chat_join_request, on_message
from Mikobot.logger import LOGGER
from Mikobot.plugins.helper_funcs.alternate import typing_action
from Mikobot.plugins.helper_funcs.chat_status import check_admin
from Mikobot.plugins.helper_funcs.string_handling import extract_time
from Mikobot.utils.consts import ChatID
from Mikobot.utils.filters import GROUPS
from Mikobot.utils.parser import mention_html

# Pending delayed kicks. Holding the task keeps it from being garbage collected
# mid-sleep, and lets the failure be logged instead of vanishing.
_KICK_TASKS = set()

WORDS = (
    "river",
    "stone",
    "cloud",
    "tiger",
    "ember",
    "ocean",
    "birch",
    "candle",
    "falcon",
    "meadow",
    "anchor",
    "bridge",
    "cobalt",
    "dragon",
    "fable",
    "granite",
    "harbor",
    "ivory",
    "jungle",
    "kernel",
    "lantern",
    "marble",
    "nectar",
    "orchid",
    "pebble",
    "quartz",
    "ripple",
    "summit",
    "thistle",
)

# Wrong answers get a short ban: a bot will not brute force one, and a human
# who misclicked waits out a minute rather than being stuck forever.
FAIL_BAN_SECONDS = 60
# How long an unanswered private challenge stays valid.
CHALLENGE_TTL = 15 * 60

# (chat_id, user_id) -> {"answer": str, "kind": str, "expires": float}
# Both a size and a time cap: a join burst must not grow this without bound, and
# an abandoned challenge is dead once its TTL passes.
CHALLENGES: TTLCache = TTLCache(maxsize=10_000, ttl=CHALLENGE_TTL)


def _full_permissions() -> ChatPermissions:
    return ChatPermissions(
        can_send_messages=True,
        can_send_audios=True,
        can_send_documents=True,
        can_send_photos=True,
        can_send_videos=True,
        can_send_video_notes=True,
        can_send_voice_notes=True,
        can_send_polls=True,
        can_send_other_messages=True,
        can_invite_users=True,
        can_pin_messages=True,
        can_change_info=True,
        can_add_web_page_previews=True,
        can_manage_topics=False,
    )


def _math_options(answer: int) -> list[str]:
    seen = {answer}
    options: list[str] = []
    candidates = [answer + delta for delta in (-3, -2, -1, 1, 2, 3, 4, -4, 5, -5)]
    random.shuffle(candidates)
    for value in candidates:
        if value < 0 or value in seen:
            continue
        seen.add(value)
        options.append(str(value))
        if len(options) == OPTIONS_PER_CHALLENGE - 1:
            break
    while len(options) < OPTIONS_PER_CHALLENGE - 1:
        value = answer + random.randint(6, 30)
        if value in seen:
            continue
        seen.add(value)
        options.append(str(value))
    options.insert(random.randrange(len(options) + 1), str(answer))
    return options


def gen_math():
    """A small arithmetic question. Subtraction is ordered so it cannot be
    negative, and never asks for zero, which is the easiest thing to guess."""
    op = random.choice(("+", "-", "*"))
    if op == "-":
        a = random.randint(3, 12)
        b = random.randint(2, a - 1)
    else:
        a = random.randint(2, 12)
        b = random.randint(2, 12)
    answer = {"+": a + b, "-": a - b, "*": a * b}[op]
    return f"{a} {op} {b}", str(answer), _math_options(answer)


OPTIONS_PER_CHALLENGE = 4


def _render_captcha_image(text: str) -> io.BytesIO:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    width, height = 280, 100
    image = Image.new("RGB", (width, height), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    for _ in range(6):
        draw.line(
            [
                (random.randint(0, width), random.randint(0, height)),
                (random.randint(0, width), random.randint(0, height)),
            ],
            fill=(random.randint(120, 200),) * 3,
            width=2,
        )
    try:
        font = ImageFont.truetype("arial.ttf", 42)
    except Exception:
        font = ImageFont.load_default(42)
    x = 20
    for ch in text:
        y = random.randint(16, 36)
        ch_img = Image.new("RGBA", (60, 72), (0, 0, 0, 0))
        ch_draw = ImageDraw.Draw(ch_img)
        ch_draw.text((5, 5), ch, fill=(30, 30, 30), font=font)
        ch_img = ch_img.rotate(
            random.randint(-25, 25), expand=1, fillcolor=(0, 0, 0, 0)
        )
        image.paste(ch_img, (x, y), ch_img)
        x += 38 if len(text) > 5 else 44
    for _ in range(250):
        draw.point(
            (random.randint(0, width - 1), random.randint(0, height - 1)),
            fill=(random.randint(80, 180),) * 3,
        )
    image = image.filter(ImageFilter.SMOOTH)
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    buf.name = "captcha.png"
    buf.seek(0)
    return buf


def _neighbour(word: str) -> str:
    index = random.randrange(len(word))
    return word[:index] + random.choice(string.ascii_lowercase) + word[index + 1 :]


def _options(answer: str, decoys) -> list:
    """Shuffle the answer among distinct decoys.

    Near-miss decoys collide often, and a shortened list would be a giveaway,
    so the pool is topped up from WORDS until there are a full four. The answer
    is placed at a random index rather than shuffled into place, which is the
    same thing but keeps the count fixed.
    """
    seen = {answer.lower()}
    options = []
    for decoy in decoys:
        key = str(decoy).lower()
        if key in seen:
            continue
        seen.add(key)
        options.append(decoy)
    pool = [w for w in WORDS if w.lower() not in seen]
    random.shuffle(pool)
    while len(options) < OPTIONS_PER_CHALLENGE - 1 and pool:
        options.append(pool.pop())
    options.insert(random.randrange(len(options) + 1), answer)
    return options


def gen_text():
    correct = random.choice(WORDS)
    decoys = random.sample([w for w in WORDS if w != correct], 3)
    return correct, _options(correct, decoys)


def gen_text2():
    """Harder than text: near-miss decoys, and case is significant.

    The decoys are single-letter edits of the answer, so a reader has to
    actually look rather than pick the word that reads right, and the answer
    is capitalised at random so the casing cannot be leaned on.
    """
    base = random.choice(WORDS)
    correct = base.capitalize() if random.random() < 0.5 else base.upper()
    raw_decoys = []
    for _ in range(3):
        variant = _neighbour(base)
        raw_decoys.append(
            variant.capitalize() if correct.isupper() is False else variant.upper()
        )
    # A decoy that differs only by case would be indistinguishable. Two equal
    # decoys would leave a gap that _options fills from plain lowercase words.
    decoys = []
    for decoy in raw_decoys:
        if decoy == correct or decoy.lower() == correct.lower():
            continue
        if decoy.lower() not in {d.lower() for d in decoys}:
            decoys.append(decoy)
    upper = correct.isupper()
    seen = {d.lower() for d in decoys}
    while len(decoys) < 3:
        variant = _neighbour(base)
        if variant.lower() == base or variant.lower() in seen:
            continue
        seen.add(variant.lower())
        decoys.append(variant.upper() if upper else variant.capitalize())
    return correct, _options(correct, decoys)


def _store_challenge(chat_id, user_id, answer: str, kind: str, options=None) -> None:
    now = time.time()
    # The options are kept alongside the answer: a callback carries only an
    # index, so regenerating the list later would not match what was shown.
    CHALLENGES[(chat_id, user_id)] = {
        "answer": answer,
        "kind": kind,
        "options": list(options or ()),
        "expires": now + CHALLENGE_TTL,
    }


def _take_challenge(chat_id, user_id):
    entry = CHALLENGES.get((chat_id, user_id))
    if entry is None:
        return None
    if entry["expires"] < time.time():
        CHALLENGES.pop((chat_id, user_id), None)
        return None
    return entry


def _drop_challenge(chat_id, user_id) -> None:
    CHALLENGES.pop((chat_id, user_id), None)


async def _fail(chat_id, user_id, message: Message = None) -> None:
    """A wrong answer is a short ban, not a mute."""
    _drop_challenge(chat_id, user_id)
    try:
        until_dt = datetime.fromtimestamp(
            int(time.time()) + FAIL_BAN_SECONDS, timezone.utc
        )
        await client.ban_chat_member(chat_id, user_id, until_date=until_dt)
    except RPCError:
        LOGGER.exception("Captcha ban failed for %s in %s", user_id, chat_id)
        return
    if message is not None:
        try:
            await message.reply_text(
                "Incorrect answer. You have been banned for a minute."
                " Try joining again later.",
            )
        except RPCError:
            pass


async def _pass(chat_id, user_id, approve: bool = False) -> None:
    """Unmute and remember the solve, so the user is never asked again."""
    _drop_challenge(chat_id, user_id)
    try:
        await client.restrict_chat_member(chat_id, user_id, _full_permissions())
    except RPCError:
        LOGGER.exception("Captcha unmute failed for %s in %s", user_id, chat_id)
    if approve:
        try:
            await client.approve_chat_join_request(chat_id, user_id)
        except RPCError:
            LOGGER.exception(
                "Join request approval failed for %s in %s", user_id, chat_id
            )
    await asyncio.to_thread(sql.mark_solved, chat_id, user_id)


def _should_challenge(chat_id, user_id, settings) -> bool:
    """Only unknown humans, and never the accounts that cannot be muted."""
    if not settings["enabled"]:
        return False
    if user_id in (ChatID.SERVICE_CHAT, ChatID.ANONYMOUS_ADMIN):
        return False
    return not sql.has_solved(chat_id, user_id)


@on_message(GROUPS, filters.new_chat_members, chained=True)
async def on_join(client, message: Message) -> str:
    """Mute a new member and attach the captcha prompt.

    Registered before the welcome handlers, because the challenge has to be
    attached while the service message is still there to reply to.
    """
    members = message.new_chat_members
    if not members:
        return ""
    chat = message.chat
    settings = await asyncio.to_thread(sql.get_settings, chat.id)
    if not settings["enabled"]:
        return ""

    for member in members:
        if member.is_bot:
            continue
        if not _should_challenge(chat.id, member.id, settings):
            continue
        try:
            until_dt = (
                datetime.fromtimestamp(
                    int(time.time()) + settings["mute_time"], timezone.utc
                )
                if settings["mute_time"]
                else None
            )
            await client.restrict_chat_member(
                chat.id,
                member.id,
                permissions=ChatPermissions(can_send_messages=False),
                until_date=until_dt,
            )
        except RPCError:
            LOGGER.exception("Captcha mute failed for %s in %s", member.id, chat.id)
            continue

        if settings["mode"] == sql.MODE_BUTTON:
            await _button_prompt(message, member, settings)
        else:
            await _private_prompt(message, member, settings)

        if settings["kick_enabled"]:
            # Hold a reference: a bare create_task can be collected while the
            # kick is still pending, which discards the failure instead of
            # logging it.
            task = asyncio.create_task(
                _kick_later(chat.id, member.id, settings["kick_time"])
            )
            _KICK_TASKS.add(task)
            task.add_done_callback(_KICK_TASKS.discard)
            task.add_done_callback(_report_kick_outcome)

    return ""


async def _button_prompt(message, member, settings) -> None:
    """Button mode: solved in the chat with one press."""
    body = (
        f"{mention_html(member.id, member.first_name)}\n"
        f"You have been muted until you confirm you are human."
    )
    if settings["show_rules"]:
        rules = await asyncio.to_thread(rules_sql.get_rules, message.chat.id)
        if rules:
            body += f"\n\n<b>Rules</b>\n{html.escape(rules)}"
    try:
        await message.reply_text(
            body,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text=settings["button_text"],
                            callback_data=f"captcha_pass_{message.chat.id}_{member.id}",
                        )
                    ]
                ]
            ),
        )
    except RPCError:
        LOGGER.exception("Could not post the captcha prompt in %s", message.chat.id)


async def _private_prompt(message, member, settings) -> None:
    """Text and math modes are answered in private.

    The group message only carries the button; the question goes to the user
    directly so a bot in the group cannot read the challenge off the screen.
    """
    _store_challenge(message.chat.id, member.id, "", settings["mode"])
    try:
        await message.reply_text(
            f"{mention_html(member.id, member.first_name)}\n"
            f"I have sent you a private message to prove you are human.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text=settings["button_text"],
                            callback_data=f"captcha_pm_{message.chat.id}_{member.id}",
                        )
                    ]
                ]
            ),
        )
    except RPCError:
        LOGGER.exception("Could not post the captcha prompt in %s", message.chat.id)


async def _send_private_challenge(user, chat_id, settings) -> bool:
    """Send the actual question. False when the user cannot be reached."""
    mode = settings["mode"]
    options = ()
    photo = None
    if mode == sql.MODE_MATH:
        question, answer, options = gen_math()
        body = f"<b>What is {question}?</b>"
    elif mode == sql.MODE_TEXT2:
        answer, options = gen_text2()
        body = "<b>Which word matches the picture?</b>\n<i>Case matters.</i>"
        photo = _render_captcha_image(answer)
    else:
        answer, options = gen_text()
        body = "<b>Which word matches the picture?</b>"
        photo = _render_captcha_image(answer)

    _store_challenge(chat_id, user.id, answer, mode, options)

    keyboard = None
    if mode in (sql.MODE_MATH, sql.MODE_TEXT, sql.MODE_TEXT2):
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=html.escape(option),
                        callback_data=f"captcha_ans_{chat_id}_{user.id}_{index}",
                    )
                ]
                for index, option in enumerate(options)
            ]
        )

    rules_text = ""
    if settings["show_rules"]:
        rules = await asyncio.to_thread(rules_sql.get_rules, chat_id)
        if rules:
            rules_text = f"\n\n<b>Rules</b>\n{html.escape(rules)}"

    try:
        if photo is not None:
            caption = body + rules_text
            if len(caption) > 1024:
                await client.send_photo(
                    user.id,
                    photo=photo,
                    caption=body,
                    parse_mode=ParseMode.HTML,
                    reply_markup=keyboard,
                )
                await client.send_message(
                    user.id,
                    rules_text.strip(),
                    parse_mode=ParseMode.HTML,
                )
            else:
                await client.send_photo(
                    user.id,
                    photo=photo,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=keyboard,
                )
        else:
            await client.send_message(
                user.id,
                body + rules_text,
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
            )
    except RPCError:
        # No PM, no captcha: the user cannot pass, so do not leave them muted.
        await _fail(chat_id, user.id)
        return False
    return True


async def _kick_later(chat_id, user_id, delay: int) -> None:
    """Kick someone who never solved it, and let them try again later."""
    await asyncio.sleep(delay)
    if sql.has_solved(chat_id, user_id):
        return
    try:
        await client.unban_chat_member(chat_id, user_id)
    except RPCError:
        LOGGER.exception("Captcha kick failed for %s in %s", user_id, chat_id)
        return
    # The kick is what lets them be challenged again next time.
    await asyncio.to_thread(sql.reset_solved, chat_id, user_id)


def _report_kick_outcome(task: asyncio.Task) -> None:
    """Surface a kick that died outside its own try block.

    _kick_later only guards the Telegram call, so a failure in the sql layer
    escapes the task. Without retrieving the exception, asyncio reports
    "Task exception was never retrieved" on the next collection, detached from
    the join that triggered it.
    """
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        LOGGER.error(
            "Scheduled captcha kick failed",
            exc_info=(type(error), error, error.__traceback__),
        )


@on_callback(filters.regex(r"^captcha_(?:pass|pm)_-?\d+_-?\d+$"), chained=True)
async def button_callback(client, query: CallbackQuery) -> str:
    parts = query.data.split("_")
    if parts[1] == "pass":
        chat_id, user_id = int(parts[2]), int(parts[3])
        expected = user_id
        if query.from_user.id != expected:
            await query.answer("This is not your prompt.", show_alert=True)
            return ""
        settings = await asyncio.to_thread(sql.get_settings, chat_id)
        if settings["mode"] != sql.MODE_BUTTON:
            await query.answer("Finish in private.", show_alert=True)
            return ""
        await _pass(chat_id, user_id)
        await query.message.edit_text(
            f"{mention_html(query.from_user.id, query.from_user.first_name)} "
            f"is verified, and has been unmuted.",
            parse_mode=ParseMode.HTML,
        )
        await query.answer("Correct. You are unmuted.")
        return ""

    # captcha_pm: hand the challenge over to private chat.
    chat_id, user_id = int(parts[2]), int(parts[3])
    if query.from_user.id != user_id:
        await query.answer("This is not your prompt.", show_alert=True)
        return ""
    settings = await asyncio.to_thread(sql.get_settings, chat_id)
    if await _send_private_challenge(query.from_user, chat_id, settings):
        await query.answer("Check your private messages.", show_alert=True)
    else:
        await query.answer(
            "I could not message you, so I could not verify you.", show_alert=True
        )
    return ""


@on_callback(filters.regex(r"^captcha_ans_-?\d+_-?\d+_\d+$"), chained=True)
async def answer_callback(client, query: CallbackQuery) -> str:
    _, _, chat_raw, user_raw, index_raw = query.data.split("_")
    chat_id, user_id, index = int(chat_raw), int(user_raw), int(index_raw)
    if query.from_user.id != user_id:
        await query.answer("This is not your challenge.", show_alert=True)
        return ""

    entry = _take_challenge(chat_id, user_id)
    if entry is None:
        await query.answer(
            "That challenge expired. Join again for a new one.", show_alert=True
        )
        return ""

    options = entry.get("options") or []
    if index < 0 or index >= len(options):
        await query.answer("Pick one of the buttons.", show_alert=True)
        return ""

    if options[index] == entry["answer"]:
        # approve=True so a join-request user is actually admitted, not just
        # marked as verified while still stuck outside.
        await _pass(chat_id, user_id, approve=True)
        await query.answer("Correct. You are verified.", show_alert=True)
    else:
        await _fail(chat_id, user_id, query.message)
        await query.answer("Wrong answer.", show_alert=True)
    return ""


@on_chat_join_request(chained=True)
async def on_join_request(client, join_request: ChatJoinRequest) -> str:
    """A join request is answered in private before the user is admitted."""
    chat = join_request.chat
    user = join_request.from_user
    settings = await asyncio.to_thread(sql.get_settings, chat.id)
    if not settings["enabled"]:
        return ""
    if await asyncio.to_thread(sql.has_solved, chat.id, user.id):
        try:
            await client.approve_chat_join_request(chat.id, user.id)
        except RPCError:
            LOGGER.exception("Join approval failed for %s in %s", user.id, chat.id)
        return ""

    _store_challenge(chat.id, user.id, "", settings["mode"])
    body = (
        f"You asked to join <b>{html.escape(chat.title or 'a group')}</b>."
        f"\nPress the button to prove you are human, and you will be admitted."
    )
    if settings["show_rules"] and settings["mode"] == sql.MODE_BUTTON:
        rules = await asyncio.to_thread(rules_sql.get_rules, chat.id)
        if rules:
            body += f"\n\n<b>Rules</b>\n{html.escape(rules)}"
    try:
        await client.send_message(
            user.id,
            body,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text=settings["button_text"],
                            callback_data=f"captcha_join_{chat.id}_{user.id}",
                        )
                    ]
                ]
            ),
        )
    except RPCError:
        LOGGER.warning("Cannot message %s, leaving the join request pending", user.id)
    return ""


@on_callback(filters.regex(r"^captcha_join_-?\d+_-?\d+$"), chained=True)
async def join_button(client, query: CallbackQuery) -> str:
    _, _, chat_raw, user_raw = query.data.split("_")
    chat_id, user_id = int(chat_raw), int(user_raw)
    if query.from_user.id != user_id:
        await query.answer("This is not your prompt.", show_alert=True)
        return ""

    settings = await asyncio.to_thread(sql.get_settings, chat_id)
    if settings["mode"] == sql.MODE_BUTTON:
        try:
            await client.approve_chat_join_request(chat_id, user_id)
        except RPCError:
            await query.answer("I could not admit you right now.", show_alert=True)
            return ""
        await asyncio.to_thread(sql.mark_solved, chat_id, user_id)
        await query.answer("You are verified and admitted.", show_alert=True)
        return ""

    if await _send_private_challenge(query.from_user, chat_id, settings):
        await query.answer("Answer it in this chat to be admitted.", show_alert=True)
    else:
        await query.answer(
            "I could not message you, so I could not verify you.", show_alert=True
        )
    return ""


@on_message(filters.private, filters.text, chained=True)
async def math_answer(client, message: Message) -> str:
    """Read a typed answer for the math mode, which has no buttons.

    Private only: a challenge answered in the group would be visible to
    everyone, including any bot watching.
    """
    if message.chat.type != ChatType.PRIVATE:
        return ""
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[0].lstrip("-").isdigit():
        return ""

    chat_id, user_id = int(parts[0]), message.from_user.id
    entry = _take_challenge(chat_id, user_id)
    if entry is None or entry["kind"] != sql.MODE_MATH or not entry["answer"]:
        return ""

    if parts[1] == entry["answer"]:
        await _pass(chat_id, user_id, approve=True)
        await message.reply_text("Correct. You are verified.")
    else:
        await _fail(chat_id, user_id, message)
    return ""


@on_message(GROUPS, filters.command("captcha"), chained=True)
@check_admin(permission="can_restrict_members", is_both=True)
@typing_action
async def captcha(client, message: Message) -> str:
    chat = message.chat
    user = message.from_user
    args = message.command[1:] if len(message.command) > 1 else []

    if not args:
        settings = await asyncio.to_thread(sql.get_settings, chat.id)
        await message.reply_text(
            f"CAPTCHA is <b>{'on' if settings['enabled'] else 'off'}</b>\n"
            f"Mode: <code>{html.escape(settings['mode'])}</code>\n"
            f"Button text: <code>{html.escape(settings['button_text'])}</code>\n"
            f"Kick unsolved after: <code>{_fmt(settings['kick_time'])}</code>\n"
            f"Auto-unmute after: <code>{_fmt(settings['mute_time'])}</code>\n"
            f"Show rules: <code>{'yes' if settings['show_rules'] else 'no'}</code>",
            parse_mode=ParseMode.HTML,
        )
        return ""

    value = args[0].lower()
    if value not in ("on", "off", "yes", "no", "true", "false", "1", "0"):
        await message.reply_text("Use `on` or `off`.")
        return ""

    enabled = value in ("on", "yes", "true", "1")

    if enabled:
        # Without a welcome message there is nowhere to attach the prompt, so
        # the user would be muted with no way out.
        welcomes = await asyncio.to_thread(welcome_sql.get_welcome_pref, chat.id)
        if not welcomes:
            await message.reply_text(
                "Enable welcome messages first, or there is nowhere to show"
                " the CAPTCHA."
            )
            return ""

    await asyncio.to_thread(sql.set_enabled, chat.id, enabled)
    await message.reply_text(
        f"CAPTCHA is now <b>{'on' if enabled else 'off'}</b>.",
        parse_mode=ParseMode.HTML,
    )
    return (
        f"<b>{html.escape(chat.title or 'chat')}:</b>\n"
        f"#CAPTCHA\n"
        f"<b>Admin:</b> {mention_html(user.id, user.first_name)}\n"
        f"Turned CAPTCHA <b>{'on' if enabled else 'off'}</b>."
    )


def _fmt(seconds: int) -> str:
    seconds = int(seconds or 0)
    if not seconds:
        return "never"
    for size, unit in ((604800, "w"), (86400, "d"), (3600, "h"), (60, "m")):
        if seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


@on_message(GROUPS, filters.command("captchamode"), chained=True)
@check_admin(permission="can_restrict_members", is_both=True)
@typing_action
async def captcha_mode(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    if not args:
        settings = await asyncio.to_thread(sql.get_settings, message.chat.id)
        await message.reply_text(
            f"CAPTCHA mode is <code>{html.escape(settings['mode'])}</code>."
            f" Options: <code>{', '.join(sql.MODES)}</code>",
            parse_mode=ParseMode.HTML,
        )
        return ""

    wanted = args[0].lower()
    if wanted not in sql.MODES:
        await message.reply_text(
            f"Use one of: <code>{', '.join(sql.MODES)}</code>.",
            parse_mode=ParseMode.HTML,
        )
        return ""

    await asyncio.to_thread(sql.set_mode, message.chat.id, wanted)
    await message.reply_text(
        f"CAPTCHA mode is now <code>{wanted}</code>.", parse_mode=ParseMode.HTML
    )


@on_message(GROUPS, filters.command(["captchabuttons", "setcaptchatext"]), chained=True)
@check_admin(permission="can_restrict_members", is_both=True)
@typing_action
async def captcha_buttons(client, message: Message):
    parts = message.text.split(None, 1)
    text = parts[1].strip() if len(parts) > 1 else ""
    if not text:
        settings = await asyncio.to_thread(sql.get_settings, message.chat.id)
        await message.reply_text(
            f"Button text is <code>{html.escape(settings['button_text'])}</code>.",
            parse_mode=ParseMode.HTML,
        )
        return ""

    # The label sits inside an InlineKeyboardButton, which renders no markup,
    # so only plain text is accepted.
    await asyncio.to_thread(sql.set_button_text, message.chat.id, text)
    await message.reply_text("Button text updated.")


@on_message(GROUPS, filters.command("resetcaptchatext"), chained=True)
@check_admin(permission="can_restrict_members", is_both=True)
@typing_action
async def captcha_reset_text(client, message: Message):
    await asyncio.to_thread(sql.set_button_text, message.chat.id, sql.DEF_BUTTON_TEXT)
    await message.reply_text(
        f"Button text reset to <code>{html.escape(sql.DEF_BUTTON_TEXT)}</code>.",
        parse_mode=ParseMode.HTML,
    )


@on_message(GROUPS, filters.command("captchakick"), chained=True)
@check_admin(permission="can_restrict_members", is_both=True)
@typing_action
async def captcha_kick(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    if not args:
        settings = await asyncio.to_thread(sql.get_settings, chat.id)
        await message.reply_text(
            f"CAPTCHA kicks are <b>{'on' if settings['kick_enabled'] else 'off'}</b>."
            f"\nTime: <code>{_fmt(settings['kick_time'])}</code>",
            parse_mode=ParseMode.HTML,
        )
        return ""

    value = args[0].lower()
    if value in ("on", "yes", "true", "1"):
        await asyncio.to_thread(sql.set_kick_enabled, chat.id, True)
        await message.reply_text("Unsolved members will be kicked.")
    elif value in ("off", "no", "false", "0"):
        await asyncio.to_thread(sql.set_kick_enabled, chat.id, False)
        await message.reply_text("CAPTCHA kicks are off.")
    else:
        await message.reply_text("Use `on` or `off`.")


@on_message(GROUPS, filters.command("captchakicktime"), chained=True)
@check_admin(permission="can_restrict_members", is_both=True)
@typing_action
async def captcha_kick_time(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    if not args:
        settings = await asyncio.to_thread(sql.get_settings, chat.id)
        await message.reply_text(
            f"Kick time is <code>{_fmt(settings['kick_time'])}</code>.",
            parse_mode=ParseMode.HTML,
        )
        return ""

    expiry = await extract_time(message, args[0])
    if not expiry:
        return ""
    seconds = expiry - int(time.time())
    # Documented bounds: too short kicks almost everyone, too long fills the
    # member list with muted accounts.
    if not sql.MIN_KICK_TIME <= seconds <= sql.MAX_KICK_TIME:
        await message.reply_text(
            "That has to be between <code>5m</code> and <code>1d</code>.",
            parse_mode=ParseMode.HTML,
        )
        return ""
    await asyncio.to_thread(sql.set_kick_time, chat.id, seconds)
    await message.reply_text(
        f"Unsolved members are now kicked after <code>{_fmt(seconds)}</code>.",
        parse_mode=ParseMode.HTML,
    )


@on_message(GROUPS, filters.command("captcharules"), chained=True)
@check_admin(permission="can_restrict_members", is_both=True)
@typing_action
async def captcha_rules(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    if not args:
        settings = await asyncio.to_thread(sql.get_settings, chat.id)
        await message.reply_text(
            f"Showing rules in the CAPTCHA is <b>{'on' if settings['show_rules'] else 'off'}</b>.",
            parse_mode=ParseMode.HTML,
        )
        return ""
    value = args[0].lower()
    if value in ("on", "yes", "true", "1"):
        await asyncio.to_thread(sql.set_show_rules, chat.id, True)
        await message.reply_text("Rules will be shown as part of the CAPTCHA.")
    elif value in ("off", "no", "false", "0"):
        await asyncio.to_thread(sql.set_show_rules, chat.id, False)
        await message.reply_text("Rules will not be shown in the CAPTCHA.")
    else:
        await message.reply_text("Use `on` or `off`.")


@on_message(GROUPS, filters.command("captchamutetime"), chained=True)
@check_admin(permission="can_restrict_members", is_both=True)
@typing_action
async def captcha_mute_time(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    if not args:
        settings = await asyncio.to_thread(sql.get_settings, chat.id)
        await message.reply_text(
            f"Auto-unmute after <code>{_fmt(settings['mute_time'])}</code>."
            + (
                "\n<i>Careful: this unmutes people who never proved anything.</i>"
                if settings["mute_time"]
                else ""
            ),
            parse_mode=ParseMode.HTML,
        )
        return ""

    if args[0].lower() == "off":
        await asyncio.to_thread(sql.set_mute_time, chat.id, 0)
        await message.reply_text("Members stay muted until they solve it.")
        return ""

    expiry = await extract_time(message, args[0])
    if not expiry:
        return ""
    seconds = expiry - int(time.time())
    await asyncio.to_thread(sql.set_mute_time, chat.id, seconds)
    await message.reply_text(
        f"Members are now unmuted automatically after <code>{_fmt(seconds)}</code>.",
        parse_mode=ParseMode.HTML,
    )


@on_message(GROUPS, filters.command("resetcaptcha"), chained=True)
@check_admin(permission="can_restrict_members", is_both=True)
@typing_action
async def captcha_reset(client, message: Message):
    """Forget who has already solved, so everyone is asked again."""
    args = message.command[1:] if len(message.command) > 1 else []
    chat = message.chat
    if not args:
        await message.reply_text(
            "Reply to someone with `/resetcaptcha` to make them redo it."
        )
        return ""

    if not args[0].isdigit():
        await message.reply_text("Give me a user id.")
        return ""

    user_id = int(args[0])
    await asyncio.to_thread(sql.reset_solved, chat.id, user_id)
    await message.reply_text(
        f"{mention_html(user_id, 'That user')} will be asked to solve the CAPTCHA again."
    )


def __migrate__(old_chat_id, new_chat_id):
    sql.migrate_chat(old_chat_id, new_chat_id)


def __chat_settings__(chat_id, user_id):
    settings = sql.get_settings(chat_id)
    return (
        f"CAPTCHA is `{'on' if settings['enabled'] else 'off'}` in mode "
        f"`{settings['mode']}`."
    )


__mod_name__ = "Captcha"

__help__ = """
The CAPTCHA mutes new members until they prove they are human. A wrong answer results in a short ban.

Welcome messages must be enabled to show the prompt. Each user is asked once per chat. Leaving and rejoining does not reset that; an admin can use `/resetcaptcha <id>` to make a user redo it.

Commands:
/captcha <on/off>: Turn the CAPTCHA on or off.
/captchamode <button/text/math/text2>: Set the challenge type. `button` needs one press. `text` and `math` are answered in private. `text2` uses close decoys and is case-sensitive.
/captchabuttons, /setcaptchatext <text>: Set the button label. Plain text only.
/resetcaptchatext: Restore the default button label.
/captchakick <on/off>: Kick members who never solve the CAPTCHA. They are asked again when they rejoin.
/captchakicktime <time>: Set the delay before that kick, between 5m and 1d.
/captchamutetime <time>: Unmute automatically after this long, or `off` to keep members muted until they solve it.
/captcharules <on/off>: Show the group rules as part of the CAPTCHA.
/resetcaptcha <user id>: Make that user solve the CAPTCHA again.

With a join-request link, the CAPTCHA is sent in private and the user is admitted once they pass. The bot needs the add users permission.
"""
