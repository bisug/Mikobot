from unittest.mock import AsyncMock, call

from pyrogram.errors import MediaInvalid

from Mikobot.plugins.search import _send_images


async def test_invalid_album_member_does_not_drop_valid_images(monkeypatch):
    results = [
        {
            "url": f"https://images.example/{index}.jpg",
            "creator": f"Creator {index}",
            "license": "by",
            "license_url": "https://license.example/",
            "source": "example",
        }
        for index in range(3)
    ]

    async def fake_get_json(url, params):
        return {"results": results}

    monkeypatch.setattr("Mikobot.plugins.search._get_json", fake_get_json)
    message = AsyncMock()
    status = AsyncMock()
    message.reply_text.return_value = status
    message.reply_media_group.side_effect = MediaInvalid()
    message.reply_photo.side_effect = [None, MediaInvalid(), None]

    await _send_images(message, "Pikachu")

    assert message.reply_photo.await_args_list == [
        call(photo="https://images.example/0.jpg"),
        call(photo="https://images.example/1.jpg"),
        call(photo="https://images.example/2.jpg"),
    ]
    status.delete.assert_awaited_once_with()
    assert "Creator 1" not in message.reply_text.await_args_list[-1].args[0]
