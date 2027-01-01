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

from sqlalchemy import Boolean, Column, String, distinct, func, inspect, select, text

from Database.sql import (
    BASE,
    ENGINE,
    SESSION,
    ensure_columns,
    run_migration,
    unit_of_work_guard,
)


class GroupLogs(BASE):
    __tablename__ = "log_channels"
    chat_id = Column(String, primary_key=True)
    log_channel = Column(String, nullable=False)

    def __init__(self, chat_id, log_channel):
        self.chat_id = str(chat_id)
        self.log_channel = str(log_channel)


class LogChannelSettings(BASE):
    __tablename__ = "log_channel_setting"
    chat_id = Column(String, primary_key=True)
    log_joins = Column(Boolean, default=True)
    log_leave = Column(Boolean, default=True)
    log_warn = Column(Boolean, default=True)
    log_action = Column(Boolean, default=True)
    # log_media = Column(Boolean)
    log_report = Column(Boolean, default=True)
    log_settings = Column(Boolean, default=True)
    log_automated = Column(Boolean, default=True)
    log_other = Column(Boolean, default=True)

    def __init__(
        self,
        chat_id: int,
        log_join: bool,
        log_leave: bool,
        log_warn: bool,
        log_action: bool,
        log_report: bool,
        log_settings: bool = True,
        log_automated: bool = True,
        log_other: bool = True,
    ):
        self.chat_id = str(chat_id)
        self.log_warn = log_warn
        self.log_joins = log_join
        self.log_leave = log_leave
        self.log_report = log_report
        self.log_action = log_action
        self.log_settings = log_settings
        self.log_automated = log_automated
        self.log_other = log_other

    def toggle_warn(self) -> bool:
        self.log_warn = not self.log_warn
        SESSION.commit()
        return self.log_warn

    def toggle_joins(self) -> bool:
        self.log_joins = not self.log_joins
        SESSION.commit()
        return self.log_joins

    def toggle_leave(self) -> bool:
        self.log_leave = not self.log_leave
        SESSION.commit()
        return self.log_leave

    def toggle_report(self) -> bool:
        self.log_report = not self.log_report
        SESSION.commit()
        return self.log_report

    def toggle_action(self) -> bool:
        self.log_action = not self.log_action
        SESSION.commit()
        return self.log_action


def _ensure_chat_id_type() -> None:
    """Widen a chat_id column an older build declared as an integer.

    Every other chat key is VARCHAR(14), and a chat id sent as an integer to a
    text column is a type error rather than a lookup.
    """
    if ENGINE is None:
        return
    inspector = inspect(ENGINE)
    if "log_channel_setting" not in inspector.get_table_names():
        return
    column = next(
        (
            column
            for column in inspector.get_columns("log_channel_setting")
            if column["name"] == "chat_id"
        ),
        None,
    )
    if column is None or column["type"].python_type is str:
        return
    with ENGINE.begin() as connection:
        connection.execute(
            text(
                'ALTER TABLE log_channel_setting ALTER COLUMN "chat_id" '
                'TYPE VARCHAR(14) USING "chat_id"::VARCHAR(14)'
            )
        )


run_migration(_ensure_chat_id_type)


def _ensure_log_categories() -> None:
    """Add the newer log-category columns to an older table."""
    ensure_columns("log_channel_setting", LogChannelSettings)


run_migration(_ensure_log_categories)

LOGS_INSERTION_LOCK = threading.RLock()
LOG_SETTING_LOCK = threading.RLock()
CHANNELS = {}

# Several user-facing categories share a column group; "user" covers both join
# and leave events, for example.
LOG_CATEGORIES = {
    "settings": ("log_settings",),
    "admin": ("log_action",),
    "user": ("log_joins", "log_leave"),
    "automated": ("log_automated",),
    "reports": ("log_report",),
    "other": ("log_other",),
}


def _category_enabled(row, column) -> bool:
    if row is None:
        return True
    value = getattr(row, column, None)
    return True if value is None else bool(value)


@unit_of_work_guard
def get_log_categories(chat_id) -> dict:
    """Return every log category, defaulting to on for an unconfigured chat."""
    row = SESSION.get(LogChannelSettings, str(chat_id))
    try:
        return {
            category: all(_category_enabled(row, column) for column in columns)
            for category, columns in LOG_CATEGORIES.items()
        }
    finally:
        SESSION.close()


@unit_of_work_guard
def set_log_category(chat_id, category, enabled) -> None:
    """Set one log category, creating the chat's settings row when needed."""
    columns = LOG_CATEGORIES[category]
    with LOG_SETTING_LOCK:
        row = SESSION.get(LogChannelSettings, str(chat_id))
        if row is None:
            row = LogChannelSettings(chat_id, True, True, True, True, True)
            SESSION.add(row)
        for column in columns:
            setattr(row, column, bool(enabled))
        SESSION.commit()


@unit_of_work_guard
def set_chat_log_channel(chat_id, log_channel):
    with LOGS_INSERTION_LOCK:
        res = SESSION.get(GroupLogs, str(chat_id))
        if res:
            res.log_channel = log_channel
        else:
            res = GroupLogs(chat_id, log_channel)
            SESSION.add(res)

        CHANNELS[str(chat_id)] = log_channel
        SESSION.commit()


def get_chat_log_channel(chat_id):
    return CHANNELS.get(str(chat_id))


@unit_of_work_guard
def stop_chat_logging(chat_id):
    with LOGS_INSERTION_LOCK:
        res = SESSION.get(GroupLogs, str(chat_id))
        if res:
            if str(chat_id) in CHANNELS:
                del CHANNELS[str(chat_id)]

            log_channel = res.log_channel
            SESSION.delete(res)
            SESSION.commit()
            return log_channel


@unit_of_work_guard
def num_logchannels():
    try:
        return SESSION.scalar(select(func.count(distinct(GroupLogs.chat_id))))
    finally:
        SESSION.close()


@unit_of_work_guard
def migrate_chat(old_chat_id, new_chat_id):
    old_key = str(old_chat_id)
    new_key = str(new_chat_id)
    with LOGS_INSERTION_LOCK, LOG_SETTING_LOCK:
        chat = SESSION.get(GroupLogs, old_key)
        moved_channel = None
        if chat is not None:
            if SESSION.get(GroupLogs, new_key) is None:
                chat.chat_id = new_key
                SESSION.add(chat)
                moved_channel = chat.log_channel
            else:
                SESSION.delete(chat)

        setting = SESSION.get(LogChannelSettings, old_key)
        if setting is not None:
            if SESSION.get(LogChannelSettings, new_key) is None:
                setting.chat_id = new_key
            else:
                SESSION.delete(setting)
        SESSION.commit()

        if moved_channel is not None:
            CHANNELS[new_key] = CHANNELS.pop(old_key, moved_channel)
        else:
            CHANNELS.pop(old_key, None)


def __load_log_channels():
    global CHANNELS
    if SESSION is None:
        return
    try:
        all_chats = SESSION.scalars(select(GroupLogs)).all()
        CHANNELS = {chat.chat_id: chat.log_channel for chat in all_chats}
    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load log_channel_sql data")
    finally:
        SESSION.close()
