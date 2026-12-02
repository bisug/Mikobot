import re
import time
from functools import lru_cache

from emoji import unicode_codes
from pyrogram.parser.utils import add_surrogates, remove_surrogates
from pyrogram.types import Message, MessageEntity

if MessageEntity.__hash__ is None:
    MessageEntity.__hash__ = lambda self: hash(
        (
            getattr(self.type, "name", str(self.type)),
            self.offset,
            self.length,
            getattr(self, "url", None),
            getattr(self.user, "id", None) if getattr(self, "user", None) else None,
        )
    )


def escape_markdown(text: str, version: int = 1, entity_type: str = None) -> str:
    """Escape Telegram Markdown text."""
    from Mikobot.utils.parser import escape_markdown as escape_markdown_v1

    if int(version) == 1:
        return escape_markdown_v1(text)
    if entity_type in ("pre", "code"):
        return text.replace("`", "\\`")
    if entity_type in ("text_link", "custom_emoji"):
        return text.replace(")", "\\)")
    return re.sub(r"([\\_*\[\]()~`>#+\-=|{}.!])", r"\\\1", text)


def _entity_type_name(entity_type) -> str:
    name = (
        entity_type.name.lower()
        if hasattr(entity_type, "name")
        else str(entity_type).lower()
    )
    return name.split(".", 1)[1] if name.startswith("messageentitytype.") else name


def _matches_entity_type(entity_type, types: list[str] = None) -> bool:
    if types is None:
        return True
    name = _entity_type_name(entity_type)
    return any(entity_type == t or name == _entity_type_name(t) for t in types)


def _extract_entity_text(text: str, entity: MessageEntity) -> str:
    if not text:
        return ""
    surrogates = add_surrogates(text)
    return remove_surrogates(surrogates[entity.offset : entity.offset + entity.length])


def entities_map(message: Message, types: list[str] = None) -> dict:
    """Extract entities from message as {entity: entity_text}."""
    if not message:
        return {}
    text = message.text or message.caption or ""
    return {
        entity: _extract_entity_text(text, entity)
        for entity in (message.entities or [])
        if _matches_entity_type(entity.type, types)
    }


def caption_entities_map(message: Message, types: list[str] = None) -> dict:
    """Caption counterpart of entities_map, for parse_caption_entities()."""
    if not message:
        return {}
    text = message.caption or ""
    return {
        entity: _extract_entity_text(text, entity)
        for entity in (message.caption_entities or [])
        if _matches_entity_type(entity.type, types)
    }


MATCH_MD = re.compile(
    r"\*(.*?)\*|"
    r"_(.*?)_|"
    r"`(.*?)`|"
    r"(?<!\\)(\[.*?\])(\(.*?\))|"
    r"(?P<esc>[*_`\[])",
)

LINK_REGEX = re.compile(r"(?<!\\)\[.+?\]\((.*?)\)")
BTN_URL_REGEX = re.compile(
    r"(\[([^\[]+?)\]\(buttonurl(?:#(primary|success|danger|default))?:(?:/{0,2})(.+?)(:same)?\))",
    re.IGNORECASE,
)
_EMOJI_REGEXP = None


def get_emoji_regexp():
    global _EMOJI_REGEXP
    if _EMOJI_REGEXP is None:
        emojis = sorted(unicode_codes.EMOJI_DATA, key=len, reverse=True)
        pattern = "(" + "|".join(re.escape(u) for u in emojis) + ")"
        _EMOJI_REGEXP = re.compile(pattern)
    return _EMOJI_REGEXP


def _selective_escape(to_parse: str) -> str:
    """
    Escape all invalid markdown

    :param to_parse: text to escape
    :return: valid markdown string
    """
    offset = 0  # offset to be used as adding a \ character causes the string to shift
    for match in MATCH_MD.finditer(to_parse):
        if match.group("esc"):
            ent_start = match.start()
            to_parse = (
                to_parse[: ent_start + offset] + "\\" + to_parse[ent_start + offset :]
            )
            offset += 1
    return to_parse


@lru_cache(maxsize=256)
def _calc_emoji_offset(to_calc) -> int:
    # Emoji take more UTF-16 code units than characters, which shifts entity
    # offsets; subtract one per emoji to compensate (compound emoji shift more).
    emoticons = get_emoji_regexp().finditer(to_calc)
    return sum(len(e.group(0).encode("utf-16-le")) // 2 - 1 for e in emoticons)


def calc_utf16_offset(full_text: str, sub_text: str) -> int:
    """Return the negative UTF-16 code-unit offset of ``sub_text`` in ``full_text``."""
    if not full_text or not sub_text:
        return 0
    idx = full_text.rfind(sub_text)
    if idx != -1:
        return -len(add_surrogates(full_text[:idx]))
    return len(add_surrogates(sub_text)) - len(add_surrogates(full_text))


def markdown_parser(
    txt: str,
    entities: dict[MessageEntity, str] = None,
    offset: int = 0,
) -> str:
    """
    Parse a string, escaping all invalid markdown entities.

    Escapes URLs so as to avoid mangling them.
    Re-adds any Telegram code entities obtained from the entities object.

    :param txt: text to parse
    :param entities: dict of message entities in text
    :param offset: UTF-16 message offset - command and notename length
    :return: valid markdown string
    """
    if not entities:
        entities = {}
    if not txt:
        return ""

    # Telegram entity offsets and lengths are UTF-16 code units, so match and
    # slice against surrogate-expanded text to prevent emoji/non-BMP drift.
    surrogates = add_surrogates(txt)
    link_spans = [
        (match.start(1), match.end(1)) for match in LINK_REGEX.finditer(surrogates)
    ]

    prev = 0
    res = ""
    sorted_entities = sorted(
        entities.items(),
        key=lambda item: (item[0].offset, item[0].length),
    )
    # Reinsert code, link and spoiler entities, escaping free-standing URLs.
    for ent, ent_text in sorted_entities:
        start = ent.offset + offset
        end_excl = start + ent.length
        if start < 0 or end_excl > len(surrogates) or start < prev:
            continue

        ent_type = _entity_type_name(ent.type)

        # Only these entity types are reinserted.
        if ent_type not in ("code", "url", "text_link", "spoiler"):
            continue

        # URL handling -> do not escape if in [](), escape otherwise.
        if ent_type == "url":
            if any(
                span_start <= start and end_excl <= span_end
                for span_start, span_end in link_spans
            ):
                continue
            # Otherwise escape the URL so Telegram does not mangle it.
            prefix = remove_surrogates(surrogates[prev:start])
            res += _selective_escape(prefix) + escape_markdown(ent_text, 2)
        elif ent_type == "code":
            prefix = remove_surrogates(surrogates[prev:start])
            res += _selective_escape(prefix) + "`" + ent_text + "`"
        elif ent_type == "text_link":
            prefix = remove_surrogates(surrogates[prev:start])
            res += _selective_escape(prefix) + "[{}]({})".format(
                ent_text,
                ent.url,
            )
        elif ent_type == "spoiler":
            prefix = remove_surrogates(surrogates[prev:start])
            res += _selective_escape(prefix) + "||" + ent_text + "||"

        prev = end_excl

    res += _selective_escape(remove_surrogates(surrogates[prev:]))
    return res


def button_markdown_parser(
    txt: str,
    entities: dict[MessageEntity, str] = None,
    offset: int = 0,
) -> (str, list):
    markdown_note = markdown_parser(txt, entities, offset)
    prev = 0
    note_data = ""
    buttons = []
    for match in BTN_URL_REGEX.finditer(markdown_note):
        # Count backslashes to tell whether the button URL is escaped.
        n_escapes = 0
        to_check = match.start(1) - 1
        while to_check >= 0 and markdown_note[to_check] == "\\":
            n_escapes += 1
            to_check -= 1

        # if even, not escaped -> create button
        if n_escapes % 2 == 0:
            style = match.group(3).lower() if match.group(3) else None
            # Build a tuple of button label, URL, newline status, and optional style.
            buttons.append(
                (match.group(2), match.group(4), bool(match.group(5)), style)
            )
            note_data += markdown_note[prev : match.start(1)]
            prev = match.end(1)
        # if odd, escaped -> move along
        else:
            note_data += markdown_note[prev : match.start(1) - 1]
            prev = match.start(1)
    else:
        note_data += markdown_note[prev:]

    return note_data, buttons


def escape_invalid_curly_brackets(text: str, valids: list[str]) -> str:
    new_text = ""
    idx = 0
    while idx < len(text):
        if text[idx] == "{":
            if idx + 1 < len(text) and text[idx + 1] == "{":
                idx += 2
                new_text += "{{{{"
                continue
            else:
                success = False
                for v in valids:
                    if text[idx:].startswith("{" + v + "}"):
                        success = True
                        break
                if success:
                    new_text += text[idx : idx + len(v) + 2]
                    idx += len(v) + 2
                    continue
                else:
                    new_text += "{{"

        elif text[idx] == "}":
            if idx + 1 < len(text) and text[idx + 1] == "}":
                idx += 2
                new_text += "}}}}"
                continue
            else:
                new_text += "}}"

        else:
            new_text += text[idx]
        idx += 1

    return new_text


SMART_OPEN = "“"
SMART_CLOSE = "”"
START_CHAR = ("'", '"', SMART_OPEN)


def split_quotes(text: str) -> list:
    if not any(text.startswith(char) for char in START_CHAR):
        return text.split(None, 1)
    counter = 1  # ignore first char -> is some kind of quote
    while counter < len(text):
        if text[counter] == "\\":
            counter += 1
        elif text[counter] == text[0] or (
            text[0] == SMART_OPEN and text[counter] == SMART_CLOSE
        ):
            break
        counter += 1
    else:
        return text.split(None, 1)

    # 1 to avoid starting quote, and counter is exclusive so avoids ending
    key = remove_escapes(text[1:counter].strip())
    # index will be in range, or `else` would have been executed and returned
    rest = text[counter + 1 :].strip()
    if not key:
        key = text[0] + text[0]
    return list(filter(None, [key, rest]))


def remove_escapes(text: str) -> str:
    return re.sub(r"\\(.)|\\$", r"\1", text, flags=re.DOTALL)


async def extract_time(message, time_val):
    """Return an absolute unix expiry, or None if the input was unusable."""
    # The error text below reports time_val[-1], which raises on empty input
    # such as "/ban @user " with the duration omitted.
    if not time_val:
        await message.reply_text("Invalid time type specified. Expected m, h, d, or w.")
        return None

    if any(time_val.endswith(unit) for unit in ("m", "h", "d", "w")):
        unit = time_val[-1]
        time_num = time_val[:-1]  # type: str
        if not time_num.isdigit():
            await message.reply_text("Invalid time amount specified.")
            return None

        if unit == "m":
            bantime = int(time.time() + int(time_num) * 60)
        elif unit == "h":
            bantime = int(time.time() + int(time_num) * 60 * 60)
        elif unit == "d":
            bantime = int(time.time() + int(time_num) * 24 * 60 * 60)
        elif unit == "w":
            bantime = int(time.time() + int(time_num) * 7 * 24 * 60 * 60)
        else:
            return None
        return bantime
    else:
        await message.reply_text(
            "Invalid time type specified. Expected m, h, d, or w, got: {}".format(
                time_val[-1],
            ),
        )
        return None


def markdown_to_html(text: str) -> str:
    from Mikobot.utils.parser import smart_format_to_html

    return smart_format_to_html(text)
