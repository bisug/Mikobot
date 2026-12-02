from Mikobot.utils.ephemeral import (
    edit_ephemeral_or_reply,
    ephemeral_params_for,
    reply_params_for,
    send_ephemeral,
    send_ephemeral_document,
    send_ephemeral_photo,
    send_ephemeral_rich,
)
from Mikobot.utils.gate import requirement

__all__ = [
    "edit_ephemeral_or_reply",
    "ephemeral_params_for",
    "reply_params_for",
    "send_ephemeral",
    "send_ephemeral_document",
    "send_ephemeral_photo",
    "send_ephemeral_rich",
    "send_message",
    "typing_action",
]


async def send_message(message, text, *args, **kwargs):
    """reply_text(); the session already retries transient failures."""
    return await message.reply_text(text, *args, **kwargs)


def typing_action(func):
    """Sends typing action while processing func command."""
    return requirement(chat_action="typing")(func)
