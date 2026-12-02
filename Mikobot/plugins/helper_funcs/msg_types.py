from enum import IntEnum, unique

from pyrogram.types import Message

from Mikobot.plugins.helper_funcs.string_handling import (
    button_markdown_parser,
    calc_utf16_offset,
    caption_entities_map,
    entities_map,
)


@unique
class Types(IntEnum):
    TEXT = 0
    BUTTON_TEXT = 1
    STICKER = 2
    DOCUMENT = 3
    PHOTO = 4
    AUDIO = 5
    VOICE = 6
    VIDEO = 7
    VIDEO_NOTE = 8


def video_note_sender(client):
    """Build a sender for video notes, which reject captions and previews."""

    async def send(chat_id, video_note, **kwargs):
        for key in ("caption", "parse_mode", "link_preview_options", "has_spoiler"):
            kwargs.pop(key, None)
        return await client.send_video_note(chat_id, video_note, **kwargs)

    return send


def get_note_type(msg: Message):
    data_type = None
    content = None
    text = ""
    raw_text = msg.text or msg.caption
    args = raw_text.split(None, 2)
    note_name = args[1]

    buttons = []
    if len(args) >= 3:
        offset = calc_utf16_offset(raw_text, args[2])
        text, buttons = button_markdown_parser(
            args[2],
            entities=entities_map(msg) or caption_entities_map(msg),
            offset=offset,
        )
        if buttons:
            data_type = Types.BUTTON_TEXT
        else:
            data_type = Types.TEXT

    elif msg.reply_to_message and not msg.reply_to_message.forum_topic_created:
        entities = entities_map(msg.reply_to_message) or caption_entities_map(
            msg.reply_to_message
        )
        msgtext = msg.reply_to_message.text or msg.reply_to_message.caption
        if len(args) >= 2 and msg.reply_to_message.text:  # not caption, text
            text, buttons = button_markdown_parser(msgtext, entities=entities)
            if buttons:
                data_type = Types.BUTTON_TEXT
            else:
                data_type = Types.TEXT

        elif msg.reply_to_message.sticker:
            content = msg.reply_to_message.sticker.file_id
            data_type = Types.STICKER

        elif msg.reply_to_message.document:
            content = msg.reply_to_message.document.file_id
            text, buttons = button_markdown_parser(msgtext, entities=entities)
            data_type = Types.DOCUMENT

        elif msg.reply_to_message.photo:
            photo = msg.reply_to_message.photo
            content = photo[-1].file_id if isinstance(photo, list) else photo.file_id
            text, buttons = button_markdown_parser(msgtext, entities=entities)
            data_type = Types.PHOTO

        elif msg.reply_to_message.audio:
            content = msg.reply_to_message.audio.file_id
            text, buttons = button_markdown_parser(msgtext, entities=entities)
            data_type = Types.AUDIO

        elif msg.reply_to_message.voice:
            content = msg.reply_to_message.voice.file_id
            text, buttons = button_markdown_parser(msgtext, entities=entities)
            data_type = Types.VOICE

        elif msg.reply_to_message.video:
            content = msg.reply_to_message.video.file_id
            text, buttons = button_markdown_parser(msgtext, entities=entities)
            data_type = Types.VIDEO

    return note_name, text, data_type, content, buttons


def get_welcome_type(msg: Message):
    data_type = None
    content = None
    text = ""

    try:
        if msg.reply_to_message and not msg.reply_to_message.forum_topic_created:
            if msg.reply_to_message.text:
                args = msg.reply_to_message.text
            else:
                args = msg.reply_to_message.caption
        else:
            args = msg.text.split(
                None,
                1,
            )
    except AttributeError:
        args = False

    if msg.reply_to_message and not msg.reply_to_message.forum_topic_created:
        if msg.reply_to_message.sticker:
            content = msg.reply_to_message.sticker.file_id
            text = None
            data_type = Types.STICKER

        elif msg.reply_to_message.document:
            content = msg.reply_to_message.document.file_id
            text = msg.reply_to_message.caption
            data_type = Types.DOCUMENT

        elif msg.reply_to_message.photo:
            photo = msg.reply_to_message.photo
            content = photo[-1].file_id if isinstance(photo, list) else photo.file_id
            text = msg.reply_to_message.caption
            data_type = Types.PHOTO

        elif msg.reply_to_message.audio:
            content = msg.reply_to_message.audio.file_id
            text = msg.reply_to_message.caption
            data_type = Types.AUDIO

        elif msg.reply_to_message.voice:
            content = msg.reply_to_message.voice.file_id
            text = msg.reply_to_message.caption
            data_type = Types.VOICE

        elif msg.reply_to_message.video:
            content = msg.reply_to_message.video.file_id
            text = msg.reply_to_message.caption
            data_type = Types.VIDEO

        elif msg.reply_to_message and msg.reply_to_message.video_note:
            content = msg.reply_to_message.video_note.file_id
            text = None
            data_type = Types.VIDEO_NOTE

    buttons = []
    if args:
        if msg.reply_to_message and not msg.reply_to_message.forum_topic_created:
            argumen = msg.reply_to_message.text or msg.reply_to_message.caption or ""
            offset = 0  # No offset needed; the target is in the reply.
            entities = entities_map(msg.reply_to_message) or caption_entities_map(
                msg.reply_to_message
            )
            text, buttons = button_markdown_parser(
                argumen,
                entities=entities,
                offset=offset,
            )
        elif isinstance(args, list) and len(args) >= 2:
            argumen = args[1]
            offset = calc_utf16_offset(msg.text, argumen)
            entities = entities_map(msg)
            text, buttons = button_markdown_parser(
                argumen,
                entities=entities,
                offset=offset,
            )

    if not data_type:
        if text and buttons:
            data_type = Types.BUTTON_TEXT
        elif text:
            data_type = Types.TEXT

    return text, data_type, content, buttons


def get_filter_type(msg: Message):
    if (
        not msg.reply_to_message
        and msg.text
        and len(msg.text.split()) >= 3
        or msg.reply_to_message
        and msg.reply_to_message.forum_topic_created
    ):
        content = None
        text = msg.text.split(None, 2)[2]
        data_type = Types.TEXT
        media_spoiler = None
    elif msg.reply_to_message and not msg.reply_to_message.forum_topic_created:
        if msg.reply_to_message.text and len(msg.text.split()) >= 2:
            content = None
            text = msg.reply_to_message.text
            data_type = Types.TEXT
            media_spoiler = None

        elif msg.reply_to_message.sticker:
            content = msg.reply_to_message.sticker.file_id
            text = None
            data_type = Types.STICKER
            media_spoiler = None

        elif msg.reply_to_message.document:
            content = msg.reply_to_message.document.file_id
            text = msg.reply_to_message.caption
            data_type = Types.DOCUMENT
            media_spoiler = None

        elif msg.reply_to_message.photo:
            photo = msg.reply_to_message.photo
            content = photo[-1].file_id if isinstance(photo, list) else photo.file_id
            text = msg.reply_to_message.caption
            data_type = Types.PHOTO
            media_spoiler = msg.reply_to_message.has_media_spoiler

        elif msg.reply_to_message.audio:
            content = msg.reply_to_message.audio.file_id
            text = msg.reply_to_message.caption
            data_type = Types.AUDIO
            media_spoiler = None

        elif msg.reply_to_message.voice:
            content = msg.reply_to_message.voice.file_id
            text = msg.reply_to_message.caption
            data_type = Types.VOICE
            media_spoiler = None

        elif msg.reply_to_message.video:
            content = msg.reply_to_message.video.file_id
            text = msg.reply_to_message.caption
            data_type = Types.VIDEO
            media_spoiler = msg.reply_to_message.has_media_spoiler

        elif msg.reply_to_message.video_note:
            content = msg.reply_to_message.video_note.file_id
            text = None
            data_type = Types.VIDEO_NOTE
            media_spoiler = None

        else:
            text = None
            data_type = None
            content = None
            media_spoiler = None
    else:
        text = None
        data_type = None
        content = None
        media_spoiler = None

    return text, data_type, content, media_spoiler
