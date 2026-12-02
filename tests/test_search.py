from unittest.mock import AsyncMock

from Mikobot.plugins.search import _send_images


async def test_images_use_openverse_thumbnails_in_one_group(monkeypatch):
    results = [
        {
            "url": f"https://images.example/original-{index}.jpg",
            "thumbnail": f"https://api.openverse.example/{index}/thumb/",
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

    await _send_images(message, "Pikachu")

    message.reply_media_group.assert_awaited_once()
    images = message.reply_media_group.await_args.kwargs["media"]
    assert [image.media for image in images] == [
        "https://api.openverse.example/0/thumb/",
        "https://api.openverse.example/1/thumb/",
        "https://api.openverse.example/2/thumb/",
    ]
    message.reply_photo.assert_not_awaited()
    status.delete.assert_awaited_once_with()
