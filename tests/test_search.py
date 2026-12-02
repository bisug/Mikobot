from types import SimpleNamespace
from unittest.mock import AsyncMock

from Mikobot.plugins.search import _send_images


async def test_images_are_downloaded_and_sent_in_one_group(monkeypatch):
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
    downloaded = []

    async def fake_get_json(url, params):
        return {"results": results}

    async def fake_download(url, timeout):
        downloaded.append(url)
        return SimpleNamespace(
            content=url.encode(),
            raise_for_status=lambda: None,
        )

    monkeypatch.setattr("Mikobot.plugins.search._get_json", fake_get_json)
    monkeypatch.setattr("Mikobot.plugins.search.state.get", fake_download)
    message = AsyncMock()
    status = AsyncMock()
    message.reply_text.return_value = status

    await _send_images(message, "Pikachu")

    message.reply_media_group.assert_awaited_once()
    images = message.reply_media_group.await_args.kwargs["media"]
    assert [image.media.read() for image in images] == [
        url.encode() for url in downloaded
    ]
    assert downloaded == [result["thumbnail"] for result in results]
    message.reply_photo.assert_not_awaited()
    status.delete.assert_awaited_once_with()
