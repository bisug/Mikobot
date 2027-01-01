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
import time

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    String,
    UnicodeText,
    distinct,
    func,
    select,
)
from sqlalchemy.dialects import postgresql

from Database.sql import (
    BASE,
    SESSION,
    ensure_columns,
    ensure_index,
    run_migration,
    unit_of_work_guard,
)


class Warns(BASE):
    __tablename__ = "warns"

    user_id = Column(BigInteger, primary_key=True)
    chat_id = Column(String, primary_key=True)
    num_warns = Column(BigInteger, default=0)
    reasons = Column(JSON().with_variant(postgresql.ARRAY(UnicodeText), "postgresql"))
    # Start of the current warn batch, so the configured expiry can drop it.
    first_warn_at = Column(BigInteger, default=0)

    def __init__(self, user_id, chat_id):
        self.user_id = user_id
        self.chat_id = str(chat_id)
        self.num_warns = 0
        self.reasons = []
        self.first_warn_at = 0

    def __repr__(self):
        return f"<{self.num_warns} ᴡᴀʀɴs ғᴏʀ {self.user_id} ɪɴ {self.chat_id} ғᴏʀ ʀᴇᴀsᴏɴs {self.reasons}>"


class WarnFilters(BASE):
    __tablename__ = "warn_filters"
    chat_id = Column(String, primary_key=True)
    keyword = Column(UnicodeText, primary_key=True, nullable=False)
    reply = Column(UnicodeText, nullable=False)

    def __init__(self, chat_id, keyword, reply):
        self.chat_id = str(chat_id)
        self.keyword = keyword
        self.reply = reply

    def __repr__(self):
        return f"<ᴘᴇʀᴍɪssɪᴏɴs ғᴏʀ {self.chat_id}>"

    def __eq__(self, other):
        return bool(
            isinstance(other, WarnFilters)
            and self.chat_id == other.chat_id
            and self.keyword == other.keyword,
        )


class WarnSettings(BASE):
    __tablename__ = "warn_settings"
    chat_id = Column(String, primary_key=True)
    warn_limit = Column(BigInteger, default=3)
    soft_warn = Column(Boolean, default=False)
    # Action at the limit: ban, tban, kick, mute or tmute.
    warn_mode = Column(UnicodeText, default="ban")
    warn_mode_value = Column(BigInteger, default=0)
    # Seconds before a warn batch expires. Zero keeps warns forever.
    warn_time = Column(BigInteger, default=0)

    def __init__(
        self,
        chat_id,
        warn_limit=3,
        soft_warn=False,
        warn_mode="ban",
        warn_mode_value=0,
        warn_time=0,
    ):
        self.chat_id = str(chat_id)
        self.warn_limit = warn_limit
        self.soft_warn = soft_warn
        self.warn_mode = warn_mode
        self.warn_mode_value = warn_mode_value
        self.warn_time = warn_time

    def __repr__(self):
        return f"<{self.chat_id} ʜᴀs {self.warn_limit} ᴘᴏssɪʙʟᴇ ᴡᴀʀɴs.>"


WARN_INSERTION_LOCK = threading.RLock()
WARN_FILTER_INSERTION_LOCK = threading.RLock()
WARN_SETTINGS_LOCK = threading.RLock()

# The warnings of a chat are listed by chat id, and the primary key starts
# with the user id, so the lookup scanned the whole table.
ensure_index("warns_chat_id_idx", "warns", "chat_id")


def _ensure_columns() -> None:
    """Add the mode and expiry columns to tables made by an older build."""
    ensure_columns("warns", Warns)
    ensure_columns("warn_settings", WarnSettings)


run_migration(_ensure_columns)

WARN_FILTERS = {}


@unit_of_work_guard
def _warn_time_setting(chat_id):
    setting = SESSION.get(WarnSettings, str(chat_id))
    return int(getattr(setting, "warn_time", 0) or 0) if setting else 0


def _expire_warns(warned_user, chat_id) -> bool:
    """Clear a batch whose first warn is older than the chat's expiry."""
    duration = _warn_time_setting(chat_id)
    if not duration or not getattr(warned_user, "first_warn_at", 0):
        return False
    if time.time() - warned_user.first_warn_at < duration:
        return False
    warned_user.num_warns = 0
    warned_user.reasons = []
    warned_user.first_warn_at = 0
    return True


@unit_of_work_guard
def warn_user(user_id, chat_id, reason=None):
    with WARN_INSERTION_LOCK:
        warned_user = SESSION.get(Warns, (user_id, str(chat_id)))
        if not warned_user:
            warned_user = Warns(user_id, str(chat_id))

        _expire_warns(warned_user, chat_id)
        if not warned_user.first_warn_at:
            warned_user.first_warn_at = int(time.time())
        warned_user.num_warns += 1
        if reason:
            warned_user.reasons = (warned_user.reasons or []) + [reason]

        reasons = warned_user.reasons
        num = warned_user.num_warns

        SESSION.add(warned_user)
        SESSION.commit()

        return num, reasons


@unit_of_work_guard
def remove_warn(user_id, chat_id):
    with WARN_INSERTION_LOCK:
        removed = False
        warned_user = SESSION.get(Warns, (user_id, str(chat_id)))

        if warned_user and warned_user.num_warns > 0:
            warned_user.num_warns -= 1
            warned_user.reasons = warned_user.reasons[:-1]
            if warned_user.num_warns == 0:
                warned_user.first_warn_at = 0
            SESSION.add(warned_user)
            SESSION.commit()
            removed = True

        SESSION.close()
        return removed


@unit_of_work_guard
def reset_warns(user_id, chat_id):
    with WARN_INSERTION_LOCK:
        warned_user = SESSION.get(Warns, (user_id, str(chat_id)))
        if warned_user:
            warned_user.num_warns = 0
            warned_user.reasons = []
            warned_user.first_warn_at = 0

            SESSION.add(warned_user)
            SESSION.commit()
        SESSION.close()


@unit_of_work_guard
def get_warns(user_id, chat_id):
    try:
        user = SESSION.get(Warns, (user_id, str(chat_id)))
        if not user:
            return None
        if _expire_warns(user, chat_id):
            SESSION.add(user)
            SESSION.commit()
        reasons = user.reasons
        num = user.num_warns
        return num, reasons
    finally:
        SESSION.close()


@unit_of_work_guard
def add_warn_filter(chat_id, keyword, reply):
    with WARN_FILTER_INSERTION_LOCK:
        warn_filt = WarnFilters(str(chat_id), keyword, reply)

        if keyword not in WARN_FILTERS.get(str(chat_id), []):
            WARN_FILTERS[str(chat_id)] = sorted(
                WARN_FILTERS.get(str(chat_id), []) + [keyword],
                key=lambda x: (-len(x), x),
            )

        SESSION.merge(warn_filt)  # merge to avoid duplicate key issues
        SESSION.commit()


@unit_of_work_guard
def remove_warn_filter(chat_id, keyword):
    with WARN_FILTER_INSERTION_LOCK:
        warn_filt = SESSION.get(WarnFilters, (str(chat_id), keyword))
        if warn_filt:
            if keyword in WARN_FILTERS.get(str(chat_id), []):
                WARN_FILTERS.get(str(chat_id), []).remove(keyword)

            SESSION.delete(warn_filt)
            SESSION.commit()
            return True
        SESSION.close()
        return False


def get_chat_warn_triggers(chat_id):
    return WARN_FILTERS.get(str(chat_id), set())


@unit_of_work_guard
def get_warn_filter(chat_id, keyword):
    try:
        return SESSION.get(WarnFilters, (str(chat_id), keyword))
    finally:
        SESSION.close()


@unit_of_work_guard
def set_warn_limit(chat_id, warn_limit):
    with WARN_SETTINGS_LOCK:
        curr_setting = SESSION.get(WarnSettings, str(chat_id))
        if not curr_setting:
            curr_setting = WarnSettings(chat_id, warn_limit=warn_limit)

        curr_setting.warn_limit = warn_limit

        SESSION.add(curr_setting)
        SESSION.commit()


@unit_of_work_guard
def set_warn_strength(chat_id, soft_warn):
    with WARN_SETTINGS_LOCK:
        curr_setting = SESSION.get(WarnSettings, str(chat_id))
        if not curr_setting:
            curr_setting = WarnSettings(chat_id, soft_warn=soft_warn)

        curr_setting.soft_warn = soft_warn
        # Keep the new mode API coherent with the legacy on/off command.
        curr_setting.warn_mode = "kick" if soft_warn else "ban"
        curr_setting.warn_mode_value = 0

        SESSION.add(curr_setting)
        SESSION.commit()


@unit_of_work_guard
def set_warn_mode(chat_id, mode, value=0):
    with WARN_SETTINGS_LOCK:
        curr_setting = SESSION.get(WarnSettings, str(chat_id))
        if not curr_setting:
            curr_setting = WarnSettings(chat_id)

        curr_setting.warn_mode = mode
        curr_setting.warn_mode_value = int(value)
        curr_setting.soft_warn = mode == "kick"

        SESSION.add(curr_setting)
        SESSION.commit()


@unit_of_work_guard
def get_warn_mode(chat_id):
    try:
        setting = SESSION.get(WarnSettings, str(chat_id))
        if not setting:
            return "ban", 0
        mode = setting.warn_mode or ("kick" if setting.soft_warn else "ban")
        return mode, int(setting.warn_mode_value or 0)
    finally:
        SESSION.close()


@unit_of_work_guard
def set_warn_time(chat_id, duration):
    with WARN_SETTINGS_LOCK:
        curr_setting = SESSION.get(WarnSettings, str(chat_id))
        if not curr_setting:
            curr_setting = WarnSettings(chat_id)

        curr_setting.warn_time = int(duration)

        SESSION.add(curr_setting)
        SESSION.commit()


@unit_of_work_guard
def get_warn_time(chat_id):
    try:
        return _warn_time_setting(chat_id)
    finally:
        SESSION.close()


@unit_of_work_guard
def get_warn_setting(chat_id):
    try:
        setting = SESSION.get(WarnSettings, str(chat_id))
        if setting:
            return setting.warn_limit, setting.soft_warn
        return 3, False

    finally:
        SESSION.close()


@unit_of_work_guard
def get_all_warns_for_chat(chat_id) -> dict:
    """user_id -> warn count, so a chat's whole warn state can be exported."""
    try:
        rows = SESSION.scalars(select(Warns).where(Warns.chat_id == str(chat_id))).all()
        return {str(row.user_id): row.num_warns for row in rows if row.num_warns}
    finally:
        SESSION.close()


@unit_of_work_guard
def num_warns():
    try:
        return SESSION.scalar(select(func.sum(Warns.num_warns))) or 0
    finally:
        SESSION.close()


@unit_of_work_guard
def num_warn_chats():
    try:
        return SESSION.scalar(select(func.count(distinct(Warns.chat_id))))
    finally:
        SESSION.close()


@unit_of_work_guard
def num_warn_filters():
    try:
        return SESSION.scalar(select(func.count()).select_from(WarnFilters))
    finally:
        SESSION.close()


@unit_of_work_guard
def num_warn_chat_filters(chat_id):
    try:
        return SESSION.scalar(
            select(func.count())
            .select_from(WarnFilters)
            .where(WarnFilters.chat_id == str(chat_id))
        )
    finally:
        SESSION.close()


@unit_of_work_guard
def num_warn_filter_chats():
    try:
        return SESSION.scalar(select(func.count(distinct(WarnFilters.chat_id))))
    finally:
        SESSION.close()


def __load_chat_warn_filters():
    global WARN_FILTERS
    if SESSION is None:
        return
    try:
        all_filters = SESSION.scalars(select(WarnFilters)).all()
        for chat_id in {x.chat_id for x in all_filters}:
            WARN_FILTERS[chat_id] = []
        for x in all_filters:
            WARN_FILTERS[x.chat_id] += [x.keyword]

        WARN_FILTERS = {
            x: sorted(set(y), key=lambda i: (-len(i), i))
            for x, y in WARN_FILTERS.items()
        }

    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load warns_sql data")
    finally:
        SESSION.close()


@unit_of_work_guard
def migrate_chat(old_chat_id, new_chat_id):
    with WARN_INSERTION_LOCK:
        chat_notes = SESSION.scalars(
            select(Warns).where(Warns.chat_id == str(old_chat_id))
        ).all()
        for note in chat_notes:
            note.chat_id = str(new_chat_id)
        SESSION.commit()

    with WARN_FILTER_INSERTION_LOCK:
        chat_filters = SESSION.scalars(
            select(WarnFilters).where(WarnFilters.chat_id == str(old_chat_id))
        ).all()
        for filt in chat_filters:
            filt.chat_id = str(new_chat_id)
        SESSION.commit()
        old_warn_filt = WARN_FILTERS.get(str(old_chat_id))
        if old_warn_filt is not None:
            WARN_FILTERS[str(new_chat_id)] = old_warn_filt
            del WARN_FILTERS[str(old_chat_id)]

    with WARN_SETTINGS_LOCK:
        chat_settings = SESSION.scalars(
            select(WarnSettings).where(WarnSettings.chat_id == str(old_chat_id))
        ).all()
        for setting in chat_settings:
            setting.chat_id = str(new_chat_id)
        SESSION.commit()
