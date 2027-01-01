"""
MIT License

Copyright (c) 2022 Aʙɪsʜɴᴏɪ

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

import threading

from sqlalchemy import BigInteger, Column, String, UnicodeText, distinct, func, select

from Database.sql import BASE, SESSION, unit_of_work_guard


class StickersFilters(BASE):
    __tablename__ = "blacklist_stickers"
    chat_id = Column(String, primary_key=True)
    trigger = Column(UnicodeText, primary_key=True, nullable=False)

    def __init__(self, chat_id, trigger):
        self.chat_id = str(chat_id)
        self.trigger = trigger

    def __repr__(self):
        return f"<sᴛɪᴄᴋᴇʀs ғɪʟᴛᴇʀ '{self.trigger}' ғᴏʀ {self.chat_id}>"

    def __eq__(self, other):
        return bool(
            isinstance(other, StickersFilters)
            and self.chat_id == other.chat_id
            and self.trigger == other.trigger,
        )


class StickerSettings(BASE):
    __tablename__ = "blsticker_settings"
    chat_id = Column(String, primary_key=True)
    blacklist_type = Column(BigInteger, default=1)
    value = Column(UnicodeText, default="0")

    def __init__(self, chat_id, blacklist_type=1, value="0"):
        self.chat_id = str(chat_id)
        self.blacklist_type = blacklist_type
        self.value = value

    def __repr__(self):
        return f"<{self.chat_id} ᴡɪʟʟ ᴇxᴇᴄᴜᴛɪɴɢ {self.blacklist_type} ғᴏʀ ʙʟᴀᴄᴋʟɪsᴛ ᴛʀɪɢɢᴇʀ.>"


STICKERS_FILTER_INSERTION_LOCK = threading.RLock()
STICKSET_FILTER_INSERTION_LOCK = threading.RLock()

CHAT_STICKERS = {}
CHAT_BLSTICK_BLACKLISTS = {}


@unit_of_work_guard
def add_to_stickers(chat_id, trigger):
    with STICKERS_FILTER_INSERTION_LOCK:
        stickers_filt = StickersFilters(str(chat_id), trigger)

        SESSION.merge(stickers_filt)  # merge to avoid duplicate key issues
        SESSION.commit()
        global CHAT_STICKERS
        if CHAT_STICKERS.get(str(chat_id), set()) == set():
            CHAT_STICKERS[str(chat_id)] = {trigger}
        else:
            CHAT_STICKERS.get(str(chat_id), set()).add(trigger)


@unit_of_work_guard
def rm_from_stickers(chat_id, trigger):
    with STICKERS_FILTER_INSERTION_LOCK:
        stickers_filt = SESSION.get(StickersFilters, (str(chat_id), trigger))
        if stickers_filt:
            if trigger in CHAT_STICKERS.get(str(chat_id), set()):
                CHAT_STICKERS.get(str(chat_id), set()).remove(trigger)

            SESSION.delete(stickers_filt)
            SESSION.commit()
            return True

        SESSION.close()
        return False


def get_chat_stickers(chat_id):
    return set(CHAT_STICKERS.get(str(chat_id), set()))


@unit_of_work_guard
def num_stickers_filters():
    try:
        return SESSION.scalar(select(func.count()).select_from(StickersFilters))
    finally:
        SESSION.close()


@unit_of_work_guard
def num_stickers_chat_filters(chat_id):
    try:
        return SESSION.scalar(
            select(func.count())
            .select_from(StickersFilters)
            .where(StickersFilters.chat_id == str(chat_id))
        )
    finally:
        SESSION.close()


@unit_of_work_guard
def num_stickers_filter_chats():
    try:
        return SESSION.scalar(select(func.count(distinct(StickersFilters.chat_id))))
    finally:
        SESSION.close()


@unit_of_work_guard
def set_blacklist_strength(chat_id, blacklist_type, value):
    # for blacklist_type
    # 0 = nothing
    # 1 = delete
    # 2 = warn
    # 3 = mute
    # 4 = kick
    # 5 = ban
    # 6 = tban
    # 7 = tmute
    with STICKSET_FILTER_INSERTION_LOCK:
        global CHAT_BLSTICK_BLACKLISTS
        curr_setting = SESSION.get(StickerSettings, str(chat_id))
        if not curr_setting:
            curr_setting = StickerSettings(
                chat_id,
                blacklist_type=int(blacklist_type),
                value=value,
            )

        curr_setting.blacklist_type = int(blacklist_type)
        curr_setting.value = str(value)
        CHAT_BLSTICK_BLACKLISTS[str(chat_id)] = {
            "blacklist_type": int(blacklist_type),
            "value": value,
        }

        SESSION.add(curr_setting)
        SESSION.commit()


@unit_of_work_guard
def get_blacklist_setting(chat_id):
    try:
        setting = CHAT_BLSTICK_BLACKLISTS.get(str(chat_id))
        if setting:
            return setting["blacklist_type"], setting["value"]
        return 1, "0"

    finally:
        SESSION.close()


def __load_CHAT_STICKERS():
    global CHAT_STICKERS
    if SESSION is None:
        return
    try:
        all_filters = SESSION.scalars(select(StickersFilters)).all()
        for chat_id in {x.chat_id for x in all_filters}:
            CHAT_STICKERS[chat_id] = []
        for x in all_filters:
            CHAT_STICKERS[x.chat_id] += [x.trigger]

        CHAT_STICKERS = {x: set(y) for x, y in CHAT_STICKERS.items()}

    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load blsticker_sql data")
    finally:
        SESSION.close()


def __load_chat_stickerset_blacklists():
    global CHAT_BLSTICK_BLACKLISTS
    if SESSION is None:
        return
    try:
        chats_settings = SESSION.scalars(select(StickerSettings)).all()
        for x in chats_settings:
            CHAT_BLSTICK_BLACKLISTS[x.chat_id] = {
                "blacklist_type": x.blacklist_type,
                "value": x.value,
            }

    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load blsticker_sql data")
    finally:
        SESSION.close()


@unit_of_work_guard
def migrate_chat(old_chat_id, new_chat_id):
    old_key = str(old_chat_id)
    new_key = str(new_chat_id)
    with STICKERS_FILTER_INSERTION_LOCK, STICKSET_FILTER_INSERTION_LOCK:
        chat_filters = SESSION.scalars(
            select(StickersFilters).where(StickersFilters.chat_id == old_key)
        ).all()
        for filt in chat_filters:
            filt.chat_id = new_key

        setting = SESSION.get(StickerSettings, old_key)
        moved_setting = False
        if setting is not None:
            if SESSION.get(StickerSettings, new_key) is None:
                setting.chat_id = new_key
                moved_setting = True
            else:
                SESSION.delete(setting)
        SESSION.commit()

        if old_key in CHAT_STICKERS:
            CHAT_STICKERS[new_key] = CHAT_STICKERS.pop(old_key)
        else:
            CHAT_STICKERS.pop(old_key, None)

        if moved_setting and old_key in CHAT_BLSTICK_BLACKLISTS:
            CHAT_BLSTICK_BLACKLISTS[new_key] = CHAT_BLSTICK_BLACKLISTS.pop(old_key)
        else:
            CHAT_BLSTICK_BLACKLISTS.pop(old_key, None)
