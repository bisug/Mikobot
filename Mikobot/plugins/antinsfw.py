import asyncio
import html
import os
import tempfile
import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pyrogram import filters
from pyrogram.enums import ChatMemberStatus, ParseMode

import Database.sql.nsfw_sql as nsfw_sql
import Database.sql.toggle_sql as sql
from Mikobot import BOT_USERNAME
from Mikobot.events import on_message
from Mikobot.logger import LOGGER
from Mikobot.utils.can_restrict import can_restrict
from Mikobot.utils.errors import capture_err

classifier = None
_classifier_error = None
NSFW_THRESHOLD = 0.55
MAX_FILE_SIZE = 10 * 1024 * 1024
SCAN_CACHE_MAX = 2000
# A short clip is judged from its thumbnail; past this length the thumbnail
# only shows the intro, so the video itself is sampled.
VIDEO_LONG_DURATION = 30
SCAN_COMMAND_COOLDOWN = 30
DELETE_WARNING_INTERVAL = 600
# The model resizes to 256 and centre-crops 224, so a smaller source is upscaled
# and loses detail. 256 is the smallest thumb that still feeds it real pixels.
MIN_THUMB_SIZE = 256
# One ONNX session already spreads over several cores; more than two at once
# only thrashes the CPU during a media burst.
SCAN_WORKERS = max(1, min(2, (os.cpu_count() or 2) // 2))
SCAN_SLOTS = asyncio.Semaphore(SCAN_WORKERS)
# Classification runs on its own pool: it is CPU-bound, and the default
# executor is what every database helper in the bot waits on.
_NSFW_POOL = ThreadPoolExecutor(max_workers=SCAN_WORKERS, thread_name_prefix="nsfw-scan")
# Downloads sit in front of the classifier. Without their own limit a media
# burst starts one Telegram download per message, and each one holds a temp
# file until the classifier gets to it.
DOWNLOAD_SLOTS = asyncio.Semaphore(4)# Videos without a usable thumbnail are sampled at several points: a single
# first frame misses content that appears later.
VIDEO_SAMPLE_FRAMES = 4
VIDEO_SAMPLE_WINDOW = 60
# A long video is read as head + tail 1 MiB chunks around a sparse file, so the
# container's moov atom is reachable wherever the muxer put it.
SPARSE_HEAD_CHUNKS = 6
SPARSE_TAIL_CHUNKS = 2
SPARSE_READ_TIMEOUT = 30
SCAN_CACHE: OrderedDict[str, object] = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CLASSIFIER_LOCK = threading.Lock()
_SCAN_COOLDOWN: dict[int, float] = {}
_DELETE_WARNINGS: dict[int, float] = {}


def get_cached_result(unique_id: str | None):
    if not unique_id:
        return None
    with _CACHE_LOCK:
        res = SCAN_CACHE.get(unique_id)
        if res is not None:
            SCAN_CACHE.move_to_end(unique_id)
            return res
    return None


def set_cached_result(unique_id: str | None, result):
    if not unique_id or result is None:
        return
    with _CACHE_LOCK:
        SCAN_CACHE[unique_id] = result
        if len(SCAN_CACHE) > SCAN_CACHE_MAX:
            SCAN_CACHE.popitem(last=False)


def get_classifier():
    global classifier, _classifier_error
    if classifier is not None:
        return classifier
    if _classifier_error is not None:
        raise RuntimeError(_classifier_error)
    # Two concurrent first messages must not load the model twice.
    with _CLASSIFIER_LOCK:
        if classifier is None:
            try:
                from opennsfw_onnx import NSFWClassifier

                classifier = NSFWClassifier(
                    # This small model scales poorly past two cores and four
                    # threads measured slower than two on a 4-core host.
                    intra_op_num_threads=2,
                    jpeg_reencode=False,
                )
                classifier.warmup()
            except ImportError as error:
                _classifier_error = "NSFW scanning is unavailable (requires opennsfw-onnx and onnxruntime)."
                raise RuntimeError(_classifier_error) from error
            except Exception as error:
                # A broken model file will not load on the next message either,
                # so remember the failure instead of retrying every scan.
                _classifier_error = f"NSFW model failed to load: {error}"
                raise RuntimeError(_classifier_error) from error
    return classifier


def _classify_sync(targets):
    c = get_classifier()
    for target in targets:
        if hasattr(target, "seek"):
            target.seek(0)
    if len(targets) == 1:
        return c.classify(targets[0])
    # One batched session.run for every sampled frame, worst score wins.
    return max(c.classify_batch(targets), key=lambda prediction: prediction.nsfw)


async def _scan(target):
    targets = target if isinstance(target, (list, tuple)) else [target]
    async with SCAN_SLOTS:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(_NSFW_POOL, _classify_sync, targets)


def _unlink(path) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except Exception:
        pass


def _cache_key(unique_id: str | None, media_type: str) -> str | None:
    # A thumbnail verdict and a frame verdict are different answers.
    return f"{unique_id}:{media_type}" if unique_id else None


def _scan_allowed(user_id) -> bool:
    if user_id is None:
        return True
    now = time.monotonic()
    last = _SCAN_COOLDOWN.get(user_id)
    if last is not None and now - last < SCAN_COMMAND_COOLDOWN:
        return False
    _SCAN_COOLDOWN[user_id] = now
    if len(_SCAN_COOLDOWN) > 500:
        _SCAN_COOLDOWN.clear()
    return True


def _warn_allowed(chat_id) -> bool:
    now = time.monotonic()
    last = _DELETE_WARNINGS.get(chat_id)
    if last is not None and now - last < DELETE_WARNING_INTERVAL:
        return False
    _DELETE_WARNINGS[chat_id] = now
    if len(_DELETE_WARNINGS) > 500:
        _DELETE_WARNINGS.clear()
    return True


def select_best_thumb(thumbs):
    if not thumbs or not isinstance(thumbs, (list, tuple)):
        return None
    sized = []
    for t in thumbs:
        fid = getattr(t, "file_id", None)
        w = getattr(t, "width", 0)
        h = getattr(t, "height", 0)
        if (
            fid
            and isinstance(w, (int, float))
            and isinstance(h, (int, float))
            and max(w, h) >= MIN_THUMB_SIZE
        ):
            sized.append((max(w, h), fid))
    if sized:
        sized.sort(key=lambda item: item[0])
        return sized[0][1]
    for t in reversed(thumbs):
        fid = getattr(t, "file_id", None)
        if fid and isinstance(fid, str):
            return fid
    return None


def get_media_unique_id(message) -> str | None:
    for attr in ("photo", "sticker", "animation", "video", "video_note", "document"):
        obj = getattr(message, attr, None)
        if obj and isinstance(getattr(obj, "file_unique_id", None), str):
            return obj.file_unique_id
    return None


def _thumbnail_id(message) -> str | None:
    for attr in ("document", "sticker", "photo", "animation", "video", "video_note"):
        obj = getattr(message, attr, None)
        if obj:
            thumb_id = select_best_thumb(getattr(obj, "thumbs", None))
            if thumb_id:
                return thumb_id
    return None


def get_original_media(message):
    """The media's own file id, ignoring any thumbnail, for the flagged record."""
    if message.document:
        mime = message.document.mime_type or ""
        if mime.startswith("image/"):
            return message.document.file_id, "image"
        if mime.startswith("video/"):
            return message.document.file_id, "video"
        return None, None
    if message.sticker:
        return message.sticker.file_id, (
            "video" if getattr(message.sticker, "is_video", False) else "image"
        )
    if message.photo:
        return message.photo.file_id, "image"
    for attr in ("animation", "video", "video_note"):
        obj = getattr(message, attr, None)
        if obj:
            return obj.file_id, "video"
    return None, None


def get_media_from_message(message):
    if message.document:
        mime = message.document.mime_type or ""
        thumb_id = select_best_thumb(getattr(message.document, "thumbs", None))
        if mime.startswith("image/"):
            if not thumb_id and int(message.document.file_size or 0) > MAX_FILE_SIZE:
                return None, None
            return (thumb_id or message.document.file_id), "image"
        if mime.startswith("video/"):
            # A video document carries no duration, so its thumbnail can hide
            # later content: sample frames and keep the thumb as a fallback.
            return message.document.file_id, "video"
        return None, None

    if message.sticker:
        if getattr(message.sticker, "is_animated", False):
            return None, None
        if getattr(message.sticker, "is_video", False):
            thumb_id = select_best_thumb(getattr(message.sticker, "thumbs", None))
            if thumb_id:
                return thumb_id, "image"
            if message.sticker.file_size and message.sticker.file_size > MAX_FILE_SIZE:
                return None, None
            return message.sticker.file_id, "video"
        if message.sticker.file_size and message.sticker.file_size > MAX_FILE_SIZE:
            return None, None
        return message.sticker.file_id, "image"

    if message.photo:
        thumb_id = select_best_thumb(getattr(message.photo, "thumbs", None))
        file_id = thumb_id or message.photo.file_id
        if (
            not thumb_id
            and message.photo.file_size
            and message.photo.file_size > MAX_FILE_SIZE
        ):
            return None, None
        return file_id, "image"

    for attr in ("animation", "video", "video_note"):
        obj = getattr(message, attr, None)
        if not obj:
            continue
        thumb_id = select_best_thumb(getattr(obj, "thumbs", None))
        duration = _media_duration(message)
        if thumb_id and (duration is None or duration <= VIDEO_LONG_DURATION):
            return thumb_id, "image"
        return obj.file_id, "video"

    return None, None


def _media_duration(message) -> float | None:
    for attr in ("video", "animation", "video_note"):
        obj = getattr(message, attr, None)
        duration = getattr(obj, "duration", None) if obj else None
        if isinstance(duration, (int, float)) and duration > 0:
            return float(duration)
    return None


def _media_file_size(message) -> int | None:
    for attr in ("document", "video", "animation", "video_note", "photo", "sticker"):
        obj = getattr(message, attr, None)
        size = getattr(obj, "file_size", None) if obj else None
        if isinstance(size, int) and size > 0:
            return size
    return None


async def _download_sparse(client, message, path, file_size):
    """Read the head and tail of a large video without downloading the middle.

    ffmpeg needs the moov atom and the start of mdat; on a seekable file that
    is all it reads for the first seconds. The rest of the file stays a hole.
    """
    head = bytearray()
    tail = bytearray()
    try:
        async with asyncio.timeout(SPARSE_READ_TIMEOUT):
            async for chunk in client.stream_media(message, limit=SPARSE_HEAD_CHUNKS):
                head += chunk
            async for chunk in client.stream_media(
                message, limit=SPARSE_TAIL_CHUNKS, offset=-SPARSE_TAIL_CHUNKS
            ):
                tail += chunk
    except Exception as exc:
        LOGGER.debug("Sparse media read failed: %s", exc)
        return None
    if not head:
        return None
    with open(path, "wb") as fp:
        fp.truncate(file_size)
        fp.write(head)
        if tail:
            fp.seek(max(len(head), file_size - len(tail)))
            fp.write(tail)
    return str(path)


def _split_jpegs(data: bytes) -> list[bytes]:
    """Cut concatenated JPEG frames out of one image2pipe stream."""
    frames = []
    start = 0
    while True:
        begin = data.find(b"\xff\xd8", start)
        if begin < 0:
            return frames
        end = data.find(b"\xff\xd9", begin + 2)
        if end < 0:
            return frames
        frames.append(data[begin : end + 2])
        start = end + 2


async def prepare_scan_file(client, message, temp_dir=None, media=None):
    file_id, media_type = media or get_media_from_message(message)
    if not file_id:
        return None

    # In-memory fast path for images: avoids all disk I/O and temp dir churn
    if not temp_dir and media_type == "image":
        try:
            bio = await client.download_media(file_id, in_memory=True)
            if bio:
                if hasattr(bio, "seek"):
                    bio.seek(0)
                return bio
        except Exception as exc:
            LOGGER.debug("In-memory media download failed, falling back: %s", exc)

    with_temp = temp_dir or tempfile.gettempdir()
    msg_id = getattr(message, "id", None) or "scan"
    chat_id = getattr(getattr(message, "chat", None), "id", "na")
    # Two scans of one message (auto and /nsfwscan) must not share a file.
    suffix = uuid.uuid4().hex[:8]
    source = Path(with_temp) / f"source_{chat_id}_{msg_id}_{suffix}.media"
    file_size = _media_file_size(message)
    sparse = media_type == "video" and bool(file_size) and file_size > MAX_FILE_SIZE
    downloaded = None
    if sparse:
        downloaded = await _download_sparse(client, message, source, file_size)
    else:
        try:
            downloaded = await client.download_media(file_id, file_name=str(source))
        except Exception as exc:
            LOGGER.debug("Media download failed for scan: %s", exc)

    if not downloaded and media_type == "video":
        # The video could not be read: fall back to its thumbnail if it has one.
        thumb_id = _thumbnail_id(message)
        if thumb_id and thumb_id != file_id:
            try:
                bio = await client.download_media(thumb_id, in_memory=True)
                if bio:
                    if hasattr(bio, "seek"):
                        bio.seek(0)
                    return bio
            except Exception as exc:
                LOGGER.debug("Thumbnail fallback failed: %s", exc)
    if not downloaded:
        return None

    if media_type == "image":
        try:
            from PIL import Image

            with Image.open(downloaded) as img:
                img.verify()
            return str(downloaded)
        except Exception:
            pass

    duration = _media_duration(message)
    window = min(duration, VIDEO_SAMPLE_WINDOW) if duration else VIDEO_SAMPLE_WINDOW
    if sparse and duration:
        # Only the head of the file is present; do not sample past it.
        head_seconds = duration * (SPARSE_HEAD_CHUNKS * 1024 * 1024) / file_size
        window = min(window, max(head_seconds, 1.0))
    fps = VIDEO_SAMPLE_FRAMES / max(window, 1.0)
    try:
        try:
            process = await asyncio.create_subprocess_exec(
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(downloaded),
                "-t",
                f"{window:.3f}",
                "-an",
                "-sn",
                "-threads",
                "2",
                "-vf",
                (
                    f"fps={fps:.6f},"
                    "scale='min(512,iw)':'min(512,ih)':force_original_aspect_ratio=decrease:flags=fast_bilinear"
                ),
                "-frames:v",
                str(VIDEO_SAMPLE_FRAMES),
                "-c:v",
                "mjpeg",
                "-q:v",
                "2",
                "-f",
                "image2pipe",
                "pipe:1",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            LOGGER.debug("ffmpeg is unavailable for scanning: %s", exc)
            return None
        try:
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=15)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            return None
    finally:
        _unlink(downloaded)

    # A truncated sparse file makes ffmpeg exit non-zero after it has already
    # written the frames it could decode, so judge by the output, not the code.
    if not stdout:
        return None
    frames = _split_jpegs(stdout)
    # A static video yields identical frames; classify each distinct one only.
    return list(dict.fromkeys(frames)) or None


async def scan_media(client, message, media=None):
    """Download, sample and classify one message's media, or return None."""
    file_id, media_type = media or get_media_from_message(message)
    if not file_id:
        return None
    cache_key = _cache_key(get_media_unique_id(message), media_type)
    result = get_cached_result(cache_key)
    if result is not None:
        return result
    # The slot covers download and classification: a queue of finished
    # downloads waiting for the classifier would keep temp files on disk.
    async with DOWNLOAD_SLOTS:
        target = await prepare_scan_file(client, message, media=(file_id, media_type))
        if not target:
            return None
        try:
            result = await _scan(target)
            set_cached_result(cache_key, result)
            return result
        finally:
            if isinstance(target, (str, Path)):
                _unlink(target)


@on_message(
    (
        filters.document
        | filters.photo
        | filters.sticker
        | filters.animation
        | filters.video
        | filters.video_note
    )
    & ~filters.private,
    chained=True,
)
@capture_err
async def detect_nsfw(client, message):
    if not sql.is_nsfw_on(message.chat.id):
        return
    if not message.from_user and not message.sender_chat:
        return
    file_id, media_type = get_media_from_message(message)
    if not file_id:
        return

    try:
        result = await scan_media(client, message, media=(file_id, media_type))
    except Exception as error:
        LOGGER.debug("NSFW scan skipped for message %s: %s", message.id, error)
        return
    if result is None or result.nsfw < NSFW_THRESHOLD:
        return

    deleted = True
    try:
        await message.delete()
    except Exception as exc:
        deleted = False
        LOGGER.warning(
            "Failed to delete NSFW message %s in chat %s: %s",
            message.id,
            message.chat.id,
            exc,
        )

    # Store the media's own id, not the thumbnail that was scanned, so a
    # moderator can still fetch the file that was flagged.
    stored_id, stored_type = get_original_media(message)
    try:
        await asyncio.to_thread(
            nsfw_sql.log_flagged_media,
            chat_id=message.chat.id,
            message_id=message.id,
            user_id=getattr(message.from_user, "id", None),
            file_id=stored_id or file_id,
            file_unique_id=get_media_unique_id(message),
            media_type=stored_type or media_type,
            nsfw_score=float(result.nsfw),
        )
    except Exception:
        LOGGER.exception(
            "Failed to store flagged media id for message %s in chat %s",
            message.id,
            message.chat.id,
        )

    if not deleted and not _warn_allowed(message.chat.id):
        LOGGER.info(
            "NSFW alert suppressed for chat %s after repeated delete failures",
            message.chat.id,
        )
        return

    if message.from_user:
        user_info = f"{message.from_user.mention} <code>{message.from_user.id}</code>"
    elif message.sender_chat:
        title = html.escape(str(getattr(message.sender_chat, "title", "Channel")))
        user_info = (
            f"<b>{title}</b> <code>{getattr(message.sender_chat, 'id', '')}</code>"
        )
    else:
        user_info = "Anonymous"

    thread_id = getattr(message, "message_thread_id", None)
    if not deleted:
        await client.send_message(
            chat_id=message.chat.id,
            text=(
                "<b>🔞 NSFW Content Detected!</b>\n\n"
                f"<b>✪ User:</b> {user_info}\n"
                f"<b>✪ Safe:</b> <code>{result.sfw:.2%}</code>\n"
                f"<b>✪ NSFW score:</b> <code>{result.nsfw:.2%}</code>\n\n"
                "<i>⚠️ Could not delete message: Please grant me 'Delete Messages' admin permission!</i>"
            ),
            parse_mode=ParseMode.HTML,
            message_thread_id=thread_id,
        )
        return

    await client.send_message(
        chat_id=message.chat.id,
        text=(
            "<b>🔞 NSFW Media Detected &amp; Deleted Successfully!</b>\n\n"
            f"<b>✪ User:</b> {user_info}\n"
            f"<b>✪ Safe:</b> <code>{result.sfw:.2%}</code>\n"
            f"<b>✪ NSFW score:</b> <code>{result.nsfw:.2%}</code>"
        ),
        parse_mode=ParseMode.HTML,
        message_thread_id=thread_id,
    )


@on_message(
    filters.command(["nsfwscan", f"nsfwscan@{BOT_USERNAME}"]),
    chained=True,
)
@capture_err
async def nsfw_scan_command(client, message):
    if not message.reply_to_message:
        await message.reply_text(
            "Reply to an image/document/sticker/animation/video to scan it."
        )
        return
    reply = message.reply_to_message
    if (
        not reply.document
        and not reply.photo
        and not reply.sticker
        and not reply.animation
        and not reply.video
        and not reply.video_note
    ):
        await message.reply_text(
            "Reply to an image/document/sticker/animation/video to scan it."
        )
        return
    if getattr(reply.sticker, "is_animated", False):
        await message.reply_text(
            "Animated stickers (.tgs) are vector animations and cannot be scanned for NSFW content."
        )
        return
    media = get_media_from_message(reply)
    if not media[0]:
        return await message.reply_text(
            "The media could not be processed for scanning (unsupported format or exceeds size limit)."
        )
    if not _scan_allowed(getattr(message.from_user, "id", None)):
        return await message.reply_text("Please wait before scanning again.")

    m = await message.reply_text("Scanning...")
    try:
        result = await scan_media(client, reply, media=media)
    except Exception as error:
        LOGGER.exception("Manual NSFW scan failed: %s", error)
        return await m.edit("NSFW scan failed. Please try again later.")
    if result is None:
        return await m.edit("The media could not be converted for scanning.")

    await m.edit(
        f"**➢ Safe:** `{result.sfw:.2%}`\n"
        f"**➢ NSFW:** `{result.nsfw:.2%}`\n"
        f"**➢ Flagged:** `{result.nsfw >= NSFW_THRESHOLD}`"
    )


@on_message(
    filters.command(["antinsfw", f"antinsfw@{BOT_USERNAME}"]) & ~filters.private,
    chained=True,
)
@can_restrict
async def nsfw_enable_disable(client, message):
    chat_id = message.chat.id
    if len(message.command) != 2:
        current_status = "enabled" if sql.is_nsfw_on(chat_id) else "disabled"
        await message.reply_text(
            f"AntiNSFW is currently **{current_status}** in this chat.\n\n"
            f"Usage: `/antinsfw [on/off]`"
        )
        return
    status = message.text.split(None, 1)[1].strip().lower()
    if status in ("on", "yes"):
        if sql.is_nsfw_on(chat_id):
            await message.reply_text("AntiNSFW is already enabled.")
            return
        sql.nsfw_on(chat_id)

        can_delete = True
        try:
            bot_member = await client.get_chat_member(chat_id, "me")
            privileges = getattr(bot_member, "privileges", None)
            if privileges:
                can_delete = bool(getattr(privileges, "can_delete_messages", False))
            elif getattr(bot_member, "status", None) != ChatMemberStatus.ADMINISTRATOR:
                can_delete = False
        except Exception:
            pass

        if not can_delete:
            await message.reply_text(
                "Enabled AntiNSFW System.\n\n"
                "⚠️ **Warning:** I do not have permission to delete messages! "
                "Please promote me to admin with 'Delete Messages' permission so I can remove NSFW content."
            )
        else:
            await message.reply_text(
                "Enabled AntiNSFW System. I will Delete Messages Containing Inappropriate Content."
            )
    elif status in ("off", "no"):
        if not sql.is_nsfw_on(chat_id):
            await message.reply_text("AntiNSFW is already disabled.")
            return
        sql.nsfw_off(chat_id)
        await message.reply_text("Disabled AntiNSFW System.")
    else:
        await message.reply_text("Unknown suffix. Use /antinsfw [on/off]")


__mod_name__ = "Anti-NSFW"

__help__ = """
🔞 Detects NSFW material and removes it.

Commands:
/antinsfw [on/off]: Enable or disable NSFW filtering in this group.
/nsfwscan <reply to message>: Scan the replied-to file for NSFW content.
"""
