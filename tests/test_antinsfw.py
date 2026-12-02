from __future__ import annotations

import tempfile
from collections import namedtuple
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from PIL import Image
from pyrogram.enums import ParseMode
from pyrogram.types import Message, Photo, Sticker, Thumbnail, Video

from Mikobot.plugins import antinsfw

Prediction = namedtuple("Prediction", ["sfw", "nsfw"])

NSFW_CHAT_ID = -10012345
SCAN_PATH = "/tmp/test.png"
NSFW_PREDICTION = Prediction(sfw=0.1, nsfw=0.9)

MEDIA_ATTRS = ("document", "photo", "animation", "video", "video_note", "sticker")


def _media_message(spec=Message, **media):
    """A message with every media slot initialized, so tests set only what matters."""
    msg = MagicMock(spec=spec)
    for name in MEDIA_ATTRS:
        setattr(msg, name, media.get(name))
    return msg


def _nsfw_message(
    *, user_id=99999, mention="@user", photo_id="test_photo_id", unique_id=None
):
    msg = _media_message(spec=None, photo=MagicMock(file_size=500, file_id=photo_id))
    if unique_id is not None:
        msg.photo.file_unique_id = unique_id
    msg.chat.id = NSFW_CHAT_ID
    msg.message_thread_id = None
    msg.from_user = MagicMock(id=user_id, mention=mention)
    msg.sender_chat = None
    msg.delete = AsyncMock()
    return msg


def test_get_media_from_message_animated_sticker():
    msg = _media_message(
        sticker=MagicMock(
            spec=Sticker, is_animated=True, is_video=False, file_size=1000
        )
    )

    file_id, media_type = antinsfw.get_media_from_message(msg)
    assert file_id is None
    assert media_type is None


def test_get_media_from_message_video_sticker():
    msg = _media_message(
        sticker=MagicMock(
            spec=Sticker,
            is_animated=False,
            is_video=True,
            file_id="video_sticker_file_id",
            file_size=1000,
        )
    )

    file_id, media_type = antinsfw.get_media_from_message(msg)
    assert file_id == "video_sticker_file_id"
    assert media_type == "video"


def test_get_media_from_message_static_sticker():
    msg = _media_message(
        sticker=MagicMock(
            spec=Sticker,
            is_animated=False,
            is_video=False,
            file_id="static_sticker_file_id",
            file_size=1000,
        )
    )

    file_id, media_type = antinsfw.get_media_from_message(msg)
    assert file_id == "static_sticker_file_id"
    assert media_type == "image"


def test_get_media_from_message_video_with_thumbs():
    thumb = MagicMock(spec=Thumbnail, file_id="thumb_file_id")
    video = MagicMock(spec=Video, file_size=10_000_000, thumbs=[thumb])
    msg = _media_message(video=video)

    file_id, media_type = antinsfw.get_media_from_message(msg)
    assert file_id == "thumb_file_id"
    assert media_type == "image"


async def test_prepare_scan_file_valid_image():
    client = AsyncMock()
    with tempfile.TemporaryDirectory() as temp_dir:
        test_img = Path(temp_dir) / "test.png"
        Image.new("RGB", (50, 50)).save(test_img)
        client.download_media.return_value = test_img

        msg = _media_message(
            photo=MagicMock(spec=Photo, file_size=500, file_id="photo_123")
        )

        scannable = await antinsfw.prepare_scan_file(client, msg, temp_dir)
        assert scannable == str(test_img)


async def test_detect_nsfw_ignores_animated_sticker():
    client = AsyncMock()
    msg = _media_message(spec=None, sticker=MagicMock(is_animated=True))
    msg.chat.id = NSFW_CHAT_ID
    msg.from_user.id = 999

    with patch("Database.sql.toggle_sql.is_nsfw_on", return_value=True):
        await antinsfw.detect_nsfw(client, msg)

    # Must not send any message to chat
    client.download_media.assert_not_called()
    msg.reply_text.assert_not_called()


async def test_nsfwscan_command_animated_sticker_friendly_message():
    client = AsyncMock()
    msg = MagicMock(spec=Message)
    msg.reply_to_message = _media_message(
        sticker=MagicMock(spec=Sticker, is_animated=True)
    )

    msg.reply_text = AsyncMock()

    await antinsfw.nsfw_scan_command(client, msg)

    msg.reply_text.assert_called_once()
    assert (
        "Animated stickers (.tgs) are vector animations"
        in msg.reply_text.call_args[0][0]
    )


async def test_detect_nsfw_deletes_and_notifies_even_for_dev_user():
    client = AsyncMock()
    msg = _nsfw_message(user_id=123456, mention="@owner")  # Even if dev/owner

    with (
        patch("Database.sql.toggle_sql.is_nsfw_on", return_value=True),
        patch("Mikobot.plugins.antinsfw.prepare_scan_file", return_value=SCAN_PATH),
        patch("Mikobot.plugins.antinsfw._scan", return_value=NSFW_PREDICTION),
    ):
        await antinsfw.detect_nsfw(client, msg)

    msg.delete.assert_called_once()
    client.send_message.assert_called_once()
    assert (
        "NSFW Media Detected &amp; Deleted Successfully"
        in client.send_message.call_args[1]["text"]
    )


async def test_detect_nsfw_stores_flagged_media_id():
    client = AsyncMock()
    msg = _nsfw_message(user_id=123456, photo_id="photo_file_id", unique_id="uniq_1")

    with (
        patch("Database.sql.toggle_sql.is_nsfw_on", return_value=True),
        patch("Mikobot.plugins.antinsfw.prepare_scan_file", return_value=SCAN_PATH),
        patch("Mikobot.plugins.antinsfw._scan", return_value=NSFW_PREDICTION),
        patch("Mikobot.plugins.antinsfw.nsfw_sql.log_flagged_media") as log_flagged,
    ):
        await antinsfw.detect_nsfw(client, msg)

    log_flagged.assert_called_once()
    kwargs = log_flagged.call_args[1]
    assert kwargs["chat_id"] == NSFW_CHAT_ID
    assert kwargs["user_id"] == 123456
    assert kwargs["file_id"] == "photo_file_id"
    assert kwargs["file_unique_id"] == "uniq_1"
    assert kwargs["media_type"] == "image"
    assert kwargs["nsfw_score"] == NSFW_PREDICTION.nsfw


async def test_detect_nsfw_escapes_channel_title_in_alert():
    client = AsyncMock()
    msg = _media_message(
        spec=None,
        photo=MagicMock(file_size=500, file_id="photo_file_id", thumbs=None),
    )
    msg.chat.id = NSFW_CHAT_ID
    msg.message_thread_id = None
    msg.from_user = None
    msg.sender_chat = MagicMock(
        id=-100123, title="<b>Evil</b> [x](https://evil.example)"
    )
    msg.delete = AsyncMock()

    with (
        patch("Database.sql.toggle_sql.is_nsfw_on", return_value=True),
        patch("Mikobot.plugins.antinsfw.prepare_scan_file", return_value=SCAN_PATH),
        patch("Mikobot.plugins.antinsfw._scan", return_value=NSFW_PREDICTION),
    ):
        await antinsfw.detect_nsfw(client, msg)

    call = client.send_message.call_args[1]
    assert call["parse_mode"] == ParseMode.HTML
    assert "&lt;b&gt;Evil" in call["text"]
    assert "https://evil.example" in call["text"]


async def test_detect_nsfw_warns_when_bot_cannot_delete():
    client = AsyncMock()
    msg = _nsfw_message()
    msg.delete.side_effect = Exception("ChatAdminRequired")

    with (
        patch("Database.sql.toggle_sql.is_nsfw_on", return_value=True),
        patch("Mikobot.plugins.antinsfw.prepare_scan_file", return_value=SCAN_PATH),
        patch("Mikobot.plugins.antinsfw._scan", return_value=NSFW_PREDICTION),
    ):
        await antinsfw.detect_nsfw(client, msg)

    msg.delete.assert_called_once()
    client.send_message.assert_called_once()
    assert "Could not delete message" in client.send_message.call_args[1]["text"]


async def test_nsfw_enable_disable_status_query():
    client = AsyncMock()
    msg = MagicMock()
    msg.chat.id = NSFW_CHAT_ID
    msg.command = ["antinsfw"]
    msg.reply_text = AsyncMock()

    with patch("Database.sql.toggle_sql.is_nsfw_on", return_value=False):
        await antinsfw.nsfw_enable_disable.__wrapped__(client, msg)

    msg.reply_text.assert_called_once()
    assert "AntiNSFW is currently **disabled**" in msg.reply_text.call_args[0][0]


async def test_nsfw_enable_disable_warns_when_bot_lacks_delete_rights():
    from pyrogram.enums import ChatMemberStatus

    client = AsyncMock()
    msg = MagicMock()
    msg.chat.id = NSFW_CHAT_ID
    msg.command = ["antinsfw", "on"]
    msg.text = "/antinsfw on"
    msg.reply_text = AsyncMock()

    bot_member = MagicMock()
    bot_member.status = ChatMemberStatus.MEMBER
    bot_member.privileges = None
    client.get_chat_member.return_value = bot_member

    with (
        patch("Database.sql.toggle_sql.is_nsfw_on", return_value=False),
        patch("Database.sql.toggle_sql.nsfw_on") as mock_on,
    ):
        await antinsfw.nsfw_enable_disable.__wrapped__(client, msg)

    mock_on.assert_called_once_with(NSFW_CHAT_ID)
    msg.reply_text.assert_called_once()
    assert "Warning" in msg.reply_text.call_args[0][0]
    assert "permission to delete messages" in msg.reply_text.call_args[0][0]


async def test_prepare_scan_file_in_memory_fast_path():
    import io

    client = AsyncMock()
    fake_bio = io.BytesIO(b"fake_image_bytes")
    client.download_media.return_value = fake_bio

    msg = _media_message(
        spec=None,
        photo=MagicMock(file_size=500, file_id="photo_in_mem_123", thumbs=None),
    )

    result = await antinsfw.prepare_scan_file(client, msg)

    client.download_media.assert_called_once_with("photo_in_mem_123", in_memory=True)
    assert result is fake_bio


async def test_lru_cache_deduplicates_media_scans():
    client = AsyncMock()
    msg = _nsfw_message(
        user_id=555, photo_id="repeat_photo_id", unique_id="unique_hash_999"
    )

    # Pre-populate cache
    antinsfw.set_cached_result(
        antinsfw._cache_key("unique_hash_999", "image"),
        Prediction(sfw=0.05, nsfw=0.95),
    )

    with (
        patch("Database.sql.toggle_sql.is_nsfw_on", return_value=True),
        patch("Mikobot.plugins.antinsfw.prepare_scan_file") as mock_prep,
        patch("Mikobot.plugins.antinsfw._scan") as mock_scan,
    ):
        await antinsfw.detect_nsfw(client, msg)

    # prepare_scan_file and _scan must NOT be called because cache matched
    mock_prep.assert_not_called()
    mock_scan.assert_not_called()
    msg.delete.assert_called_once()


def test_select_best_thumb_logic():
    class Thumb:
        def __init__(self, fid, w, h):
            self.file_id = fid
            self.width = w
            self.height = h

    t1 = Thumb("tiny", 100, 100)
    t2 = Thumb("optimal", 320, 240)
    t3 = Thumb("huge", 1280, 720)

    # Should select optimal (closest to 224 without being too small or huge)
    best = antinsfw.select_best_thumb([t1, t2, t3])
    assert best == "optimal"


async def test_prepare_scan_file_video_pipes_sampled_frames_in_memory():
    with tempfile.TemporaryDirectory() as temp_dir:
        source_path = Path(temp_dir) / "source_video.media"
        source_path.write_bytes(b"fake_video_bytes")

        client = AsyncMock()
        client.download_media.return_value = str(source_path)

        msg = _media_message(
            spec=None,
            video=MagicMock(
                file_size=500, file_id="video_123", thumbs=None, duration=12
            ),
        )

        jpeg_one = b"\xff\xd8FRAME_ONE\xff\xd9"
        jpeg_two = b"\xff\xd8FRAME_TWO\xff\xd9"
        fake_proc = AsyncMock()
        fake_proc.returncode = 0
        fake_proc.communicate = AsyncMock(return_value=(jpeg_one + jpeg_two, b""))

        with patch(
            "asyncio.create_subprocess_exec", return_value=fake_proc
        ) as mock_exec:
            result = await antinsfw.prepare_scan_file(client, msg, temp_dir)

        assert result == [jpeg_one, jpeg_two]
        assert not source_path.exists()
        args = mock_exec.call_args[0]
        assert args[0] == "ffmpeg"
        assert "mjpeg" in args
        assert "image2pipe" in args
        assert "pipe:1" in args
        # 4 frames spread over the 12 s duration.
        assert any(arg.startswith("fps=0.333333") for arg in args)


async def test_scan_batches_frames_and_keeps_worst_score():
    class FakeClassifier:
        def classify(self, target):
            raise AssertionError("single-frame path must not be used")

        def classify_batch(self, targets):
            assert targets == [b"one", b"two"]
            return [Prediction(sfw=0.9, nsfw=0.1), Prediction(sfw=0.2, nsfw=0.8)]

    with patch(
        "Mikobot.plugins.antinsfw.get_classifier", return_value=FakeClassifier()
    ):
        result = await antinsfw._scan([b"one", b"two"])

    assert result.nsfw == 0.8


def test_get_media_from_message_large_video_without_thumb_is_scannable():
    msg = _media_message(
        spec=None,
        video=MagicMock(
            spec=Video, file_id="big_video_id", file_size=80 * 1024 * 1024, thumbs=None
        ),
    )

    file_id, media_type = antinsfw.get_media_from_message(msg)
    assert file_id == "big_video_id"
    assert media_type == "video"


async def test_download_sparse_keeps_head_and_tail_only():
    file_size = 20 * 1024 * 1024
    head = b"H" * (2 * 1024 * 1024)
    tail = b"T" * (2 * 1024 * 1024)

    class FakeClient:
        def stream_media(self, message, limit=0, offset=0):
            data = tail if offset < 0 else head

            async def gen():
                yield data

            return gen()

    with tempfile.TemporaryDirectory() as temp_dir:
        path = Path(temp_dir) / "sparse.media"
        result = await antinsfw._download_sparse(
            FakeClient(), MagicMock(), path, file_size
        )

        assert result == str(path)
        assert path.stat().st_size == file_size
        with path.open("rb") as fp:
            assert fp.read(len(head)) == head
            fp.seek(-len(tail), 2)
            assert fp.read() == tail
            # The middle is a hole, not downloaded bytes.
            assert path.stat().st_blocks * 512 < file_size // 2


async def test_prepare_scan_file_uses_range_read_for_long_video():
    client = AsyncMock()
    client.stream_media = MagicMock(
        side_effect=lambda message, limit=0, offset=0: _chunks(b"X" * 1024 * 1024)
    )
    file_size = 80 * 1024 * 1024
    msg = _media_message(
        spec=None,
        video=MagicMock(
            file_id="big_video_id",
            file_size=file_size,
            thumbs=None,
            duration=600,
        ),
    )
    fake_proc = AsyncMock()
    fake_proc.returncode = 1  # truncated sparse file: frames still count
    fake_proc.communicate = AsyncMock(return_value=(b"\xff\xd8FRAME\xff\xd9", b""))

    with tempfile.TemporaryDirectory() as temp_dir:
        with patch(
            "asyncio.create_subprocess_exec", return_value=fake_proc
        ) as mock_exec:
            result = await antinsfw.prepare_scan_file(client, msg, temp_dir)

        assert result == [b"\xff\xd8FRAME\xff\xd9"]
        client.download_media.assert_not_called()
        args = mock_exec.call_args[0]
        assert "-t" in args
        assert args[args.index("-t") + 1] == "45.000"


def test_get_media_from_message_long_video_with_thumb_is_frame_sampled():
    thumb = MagicMock(spec=Thumbnail, file_id="thumb_file_id")
    msg = _media_message(
        spec=None,
        video=MagicMock(
            spec=Video,
            file_id="long_video_id",
            file_size=5 * 1024 * 1024,
            thumbs=[thumb],
            duration=600,
        ),
    )

    file_id, media_type = antinsfw.get_media_from_message(msg)
    assert file_id == "long_video_id"
    assert media_type == "video"


def test_split_jpegs_keeps_complete_frames_only():
    data = b"\xff\xd8ONE\xff\xd9\xff\xd8TWO\xff\xd9\xff\xd8TRUNCATED"

    assert antinsfw._split_jpegs(data) == [
        b"\xff\xd8ONE\xff\xd9",
        b"\xff\xd8TWO\xff\xd9",
    ]


async def test_download_sparse_returns_none_when_read_fails():
    class BrokenClient:
        def stream_media(self, message, limit=0, offset=0):
            async def gen():
                raise OSError("network down")
                yield b""

            return gen()

    with tempfile.TemporaryDirectory() as temp_dir:
        path = Path(temp_dir) / "sparse.media"
        result = await antinsfw._download_sparse(
            BrokenClient(), MagicMock(), path, 20 * 1024 * 1024
        )
        assert result is None
        assert not path.exists()


async def test_prepare_scan_file_removes_temp_when_ffmpeg_is_missing():
    with tempfile.TemporaryDirectory() as temp_dir:
        source_path = Path(temp_dir) / "source_video.media"
        source_path.write_bytes(b"fake_video_bytes")

        client = AsyncMock()
        client.download_media.return_value = str(source_path)
        msg = _media_message(
            spec=None,
            video=MagicMock(
                file_size=500, file_id="video_123", thumbs=None, duration=12
            ),
        )

        with patch(
            "asyncio.create_subprocess_exec", side_effect=FileNotFoundError("ffmpeg")
        ):
            result = await antinsfw.prepare_scan_file(client, msg, temp_dir)

        assert result is None
        assert not source_path.exists()


async def test_scan_media_removes_file_and_propagates_failure():
    client = AsyncMock()
    msg = _media_message(
        spec=None,
        photo=MagicMock(file_size=500, file_id="photo_123", thumbs=None),
    )

    with tempfile.TemporaryDirectory() as temp_dir:
        target = Path(temp_dir) / "scan.png"
        Image.new("RGB", (50, 50)).save(target)

        with (
            patch(
                "Mikobot.plugins.antinsfw.prepare_scan_file", return_value=str(target)
            ),
            patch(
                "Mikobot.plugins.antinsfw._scan", side_effect=RuntimeError("model down")
            ),
        ):
            try:
                await antinsfw.scan_media(client, msg)
            except RuntimeError:
                pass
            else:
                raise AssertionError("scan failure must propagate to the caller")

        assert not target.exists()


async def test_detect_nsfw_scan_failure_keeps_message():
    client = AsyncMock()
    msg = _nsfw_message()

    with (
        patch("Database.sql.toggle_sql.is_nsfw_on", return_value=True),
        patch("Mikobot.plugins.antinsfw.prepare_scan_file", return_value=SCAN_PATH),
        patch("Mikobot.plugins.antinsfw._scan", side_effect=RuntimeError("model down")),
    ):
        await antinsfw.detect_nsfw(client, msg)

    msg.delete.assert_not_called()
    client.send_message.assert_not_called()


def test_log_flagged_media_persists_and_prunes_old_rows(monkeypatch):
    from datetime import datetime, timedelta

    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import scoped_session, sessionmaker
    from sqlalchemy.pool import StaticPool

    import Database.sql as db
    from Database.sql import nsfw_sql

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    nsfw_sql.FlaggedMedia.__table__.create(engine)
    uow = db.UnitOfWorkSession(scoped_session(sessionmaker(bind=engine)))
    monkeypatch.setattr(db, "SESSION", uow)
    monkeypatch.setattr(nsfw_sql, "SESSION", uow)

    table = nsfw_sql.FlaggedMedia.__table__
    with engine.begin() as conn:
        conn.execute(
            table.insert().values(
                chat_id="-100",
                message_id=1,
                user_id=1,
                file_id="old",
                file_unique_id="old",
                media_type="image",
                nsfw_score=0.9,
                created=datetime.now() - timedelta(days=nsfw_sql.RETENTION_DAYS + 1),
            )
        )

    nsfw_sql.log_flagged_media(-100, 2, 1, "new", "new", "image", 0.95)

    with engine.connect() as conn:
        rows = conn.execute(select(table)).all()

    assert [row.file_unique_id for row in rows] == ["new"]


def _chunks(data):
    async def gen():
        yield data

    return gen()
