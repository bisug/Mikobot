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

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    String,
    UnicodeText,
    distinct,
    func,
    select,
)

from Database.sql import (
    BASE,
    SESSION,
    ensure_columns,
    run_migration,
    unit_of_work_guard,
)


class BlackListFilters(BASE):
    __tablename__ = "blacklist"
    chat_id = Column(String, primary_key=True)
    trigger = Column(UnicodeText, primary_key=True, nullable=False)
    # Reason and optional inline action are stored with the trigger, so one
    # trigger can ban while another only warns without touching chat settings.
    reason = Column(UnicodeText, default="")
    action = Column(String(32), default="")
    action_value = Column(UnicodeText, default="")

    def __init__(self, chat_id, trigger, reason="", action="", action_value=""):
        self.chat_id = str(chat_id)
        self.trigger = trigger
        self.reason = reason or ""
        self.action = action or ""
        self.action_value = action_value or ""

    def __repr__(self):
        return f"<ʙʟᴀᴄᴋʟɪsᴛ ғɪʟᴛᴇʀ '{self.trigger}' ғᴏʀ {self.chat_id}>"

    def __eq__(self, other):
        return bool(
            isinstance(other, BlackListFilters)
            and self.chat_id == other.chat_id
            and self.trigger == other.trigger,
        )


class BlacklistSettings(BASE):
    __tablename__ = "blacklist_settings"
    chat_id = Column(String, primary_key=True)
    blacklist_type = Column(BigInteger, default=1)
    value = Column(UnicodeText, default="0")
    # Deleting the message is separate from the action taken on the sender, so
    # an admin can ban silently while still removing the offending text.
    delete_message = Column(Boolean, default=True)
    # Owner-only master switch; each mode can then be marked silent on its own.
    silent_enabled = Column(Boolean, default=False)
    # Comma separated list of blacklist_type numbers that should act quietly.
    silent_types = Column(UnicodeText, default="")
    # Used when a trigger is added without a reason of its own.
    default_reason = Column(UnicodeText, default="")

    def __init__(self, chat_id, blacklist_type=1, value="0"):
        self.chat_id = str(chat_id)
        self.blacklist_type = blacklist_type
        self.value = value
        self.delete_message = True
        self.silent_enabled = False
        self.silent_types = ""
        self.default_reason = ""

    def __repr__(self):
        return f"<{self.chat_id} ᴡɪʟʟ ᴇxᴇᴄᴜᴛɪɴɢ {self.blacklist_type} ғᴏʀ ʙʟᴀᴄᴋʟɪsᴛ ᴛʀɪɢɢᴇʀ.>"


def _ensure_columns() -> None:
    """Add newer columns to tables made by an older build."""
    ensure_columns("blacklist_settings", BlacklistSettings)
    ensure_columns("blacklist", BlackListFilters)


run_migration(_ensure_columns)

BLACKLIST_FILTER_INSERTION_LOCK = threading.RLock()
BLACKLIST_SETTINGS_INSERTION_LOCK = threading.RLock()

CHAT_BLACKLISTS = {}
CHAT_SETTINGS_BLACKLISTS = {}


@unit_of_work_guard
def add_to_blacklist(chat_id, trigger, reason="", action="", action_value=""):
    with BLACKLIST_FILTER_INSERTION_LOCK:
        blacklist_filt = BlackListFilters(
            str(chat_id), trigger, reason, action, action_value
        )

        SESSION.merge(blacklist_filt)  # merge to avoid duplicate key issues
        SESSION.commit()
        global CHAT_BLACKLISTS
        if CHAT_BLACKLISTS.get(str(chat_id), set()) == set():
            CHAT_BLACKLISTS[str(chat_id)] = {trigger}
        else:
            CHAT_BLACKLISTS.get(str(chat_id), set()).add(trigger)


@unit_of_work_guard
def rm_from_blacklist(chat_id, trigger):
    with BLACKLIST_FILTER_INSERTION_LOCK:
        blacklist_filt = SESSION.get(BlackListFilters, (str(chat_id), trigger))
        if blacklist_filt:
            if trigger in CHAT_BLACKLISTS.get(str(chat_id), set()):
                CHAT_BLACKLISTS.get(str(chat_id), set()).remove(trigger)

            SESSION.delete(blacklist_filt)
            SESSION.commit()
            return True

        SESSION.close()
        return False


@unit_of_work_guard
def rm_all_blacklist(chat_id):
    """Clear every trigger in one chat. Returns how many were removed."""
    with BLACKLIST_FILTER_INSERTION_LOCK:
        rows = SESSION.scalars(
            select(BlackListFilters).where(BlackListFilters.chat_id == str(chat_id))
        ).all()
        for row in rows:
            SESSION.delete(row)
        SESSION.commit()
        CHAT_BLACKLISTS.pop(str(chat_id), None)
        return len(rows)


@unit_of_work_guard
def get_trigger_action(chat_id, trigger):
    """(reason, action, action_value) stored alongside one trigger."""
    try:
        row = SESSION.get(BlackListFilters, (str(chat_id), trigger))
        if row:
            return (row.reason or "", row.action or "", row.action_value or "")
    finally:
        SESSION.close()
    return ("", "", "")


def get_chat_blacklist(chat_id):
    return set(CHAT_BLACKLISTS.get(str(chat_id), set()))


@unit_of_work_guard
def num_blacklist_filters():
    try:
        return SESSION.scalar(select(func.count()).select_from(BlackListFilters))
    finally:
        SESSION.close()


@unit_of_work_guard
def num_blacklist_chat_filters(chat_id):
    try:
        return SESSION.scalar(
            select(func.count())
            .select_from(BlackListFilters)
            .where(BlackListFilters.chat_id == str(chat_id))
        )
    finally:
        SESSION.close()


@unit_of_work_guard
def num_blacklist_filter_chats():
    try:
        return SESSION.scalar(select(func.count(distinct(BlackListFilters.chat_id))))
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
    with BLACKLIST_SETTINGS_INSERTION_LOCK:
        global CHAT_SETTINGS_BLACKLISTS
        curr_setting = SESSION.get(BlacklistSettings, str(chat_id))
        if not curr_setting:
            curr_setting = BlacklistSettings(
                chat_id,
                blacklist_type=int(blacklist_type),
                value=value,
            )

        curr_setting.blacklist_type = int(blacklist_type)
        curr_setting.value = str(value)
        CHAT_SETTINGS_BLACKLISTS[str(chat_id)] = {
            "blacklist_type": int(blacklist_type),
            "value": value,
            "delete_message": bool(curr_setting.delete_message),
            "silent_enabled": bool(curr_setting.silent_enabled),
            "silent_types": curr_setting.silent_types or "",
            "default_reason": curr_setting.default_reason or "",
        }

        SESSION.add(curr_setting)
        SESSION.commit()


@unit_of_work_guard
def get_blacklist_setting(chat_id):
    try:
        setting = CHAT_SETTINGS_BLACKLISTS.get(str(chat_id))
        if setting:
            return setting["blacklist_type"], setting["value"]
        return 1, "0"

    finally:
        SESSION.close()


@unit_of_work_guard
def _mutate_setting(chat_id, **fields) -> None:
    """Update the delete/silent columns and refresh the cache entry."""
    with BLACKLIST_SETTINGS_INSERTION_LOCK:
        global CHAT_SETTINGS_BLACKLISTS
        curr = SESSION.get(BlacklistSettings, str(chat_id))
        if not curr:
            curr = BlacklistSettings(str(chat_id))
        for name, value in fields.items():
            setattr(curr, name, value)
        SESSION.add(curr)
        SESSION.commit()
        CHAT_SETTINGS_BLACKLISTS[str(chat_id)] = {
            "blacklist_type": int(curr.blacklist_type),
            "value": curr.value,
            "delete_message": bool(curr.delete_message),
            "silent_enabled": bool(curr.silent_enabled),
            "silent_types": curr.silent_types or "",
            "default_reason": curr.default_reason or "",
        }


def set_delete_message(chat_id, enabled: bool) -> None:
    _mutate_setting(chat_id, delete_message=bool(enabled))


@unit_of_work_guard
def get_delete_message(chat_id) -> bool:
    setting = CHAT_SETTINGS_BLACKLISTS.get(str(chat_id))
    if setting:
        return bool(setting.get("delete_message", True))
    try:
        curr = SESSION.get(BlacklistSettings, str(chat_id))
        return bool(curr.delete_message) if curr else True
    finally:
        SESSION.close()


def set_silent_enabled(chat_id, enabled: bool) -> None:
    """Master switch for silent blacklist actions."""
    _mutate_setting(chat_id, silent_enabled=bool(enabled))


@unit_of_work_guard
def get_silent_enabled(chat_id) -> bool:
    setting = CHAT_SETTINGS_BLACKLISTS.get(str(chat_id))
    if setting:
        return bool(setting.get("silent_enabled", False))
    try:
        curr = SESSION.get(BlacklistSettings, str(chat_id))
        return bool(curr and curr.silent_enabled)
    finally:
        SESSION.close()


def set_silent_type(chat_id, blacklist_type: int, silent: bool) -> None:
    """Mark one action mode as silent, leaving the others alone."""
    setting = CHAT_SETTINGS_BLACKLISTS.get(str(chat_id)) or {}
    current = [part for part in str(setting.get("silent_types", "")).split(",") if part]
    wanted = str(int(blacklist_type))
    present = wanted in current
    if silent and not present:
        current.append(wanted)
    elif not silent and present:
        current.remove(wanted)
    _mutate_setting(chat_id, silent_types=",".join(current))


def is_silent_type(chat_id, blacklist_type: int) -> bool:
    if not get_silent_enabled(chat_id):
        return False
    setting = CHAT_SETTINGS_BLACKLISTS.get(str(chat_id)) or {}
    return str(int(blacklist_type)) in str(setting.get("silent_types", "")).split(",")


def set_default_reason(chat_id, reason: str) -> None:
    """Set the reason used for triggers added without one."""
    _mutate_setting(chat_id, default_reason=str(reason or ""))


@unit_of_work_guard
def get_default_reason(chat_id) -> str:
    setting = CHAT_SETTINGS_BLACKLISTS.get(str(chat_id))
    if setting:
        return setting.get("default_reason", "") or ""
    try:
        curr = SESSION.get(BlacklistSettings, str(chat_id))
        return (curr.default_reason or "") if curr else ""
    finally:
        SESSION.close()


def __load_chat_blacklists():
    global CHAT_BLACKLISTS
    if SESSION is None:
        return
    try:
        all_filters = SESSION.scalars(select(BlackListFilters)).all()
        for chat_id in {x.chat_id for x in all_filters}:
            CHAT_BLACKLISTS[chat_id] = []
        for x in all_filters:
            CHAT_BLACKLISTS[x.chat_id] += [x.trigger]

        CHAT_BLACKLISTS = {x: set(y) for x, y in CHAT_BLACKLISTS.items()}

    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load blacklist_sql data")
    finally:
        SESSION.close()


def __load_chat_settings_blacklists():
    global CHAT_SETTINGS_BLACKLISTS
    if SESSION is None:
        return
    try:
        chats_settings = SESSION.scalars(select(BlacklistSettings)).all()
        for x in chats_settings:
            CHAT_SETTINGS_BLACKLISTS[x.chat_id] = {
                "blacklist_type": x.blacklist_type,
                "value": x.value,
                # Loaded from the same row so the cache agrees with the
                # database after a restart, rather than silently defaulting.
                "delete_message": bool(x.delete_message),
                "silent_enabled": bool(x.silent_enabled),
                "silent_types": x.silent_types or "",
                "default_reason": x.default_reason or "",
            }

    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load blacklist_sql data")
    finally:
        SESSION.close()


@unit_of_work_guard
def migrate_chat(old_chat_id, new_chat_id):
    old_key = str(old_chat_id)
    new_key = str(new_chat_id)
    with BLACKLIST_FILTER_INSERTION_LOCK, BLACKLIST_SETTINGS_INSERTION_LOCK:
        chat_filters = SESSION.scalars(
            select(BlackListFilters).where(BlackListFilters.chat_id == old_key)
        ).all()
        for filt in chat_filters:
            filt.chat_id = new_key

        setting = SESSION.get(BlacklistSettings, old_key)
        moved_setting = False
        if setting is not None:
            if SESSION.get(BlacklistSettings, new_key) is None:
                setting.chat_id = new_key
                moved_setting = True
            else:
                SESSION.delete(setting)
        SESSION.commit()

        if old_key in CHAT_BLACKLISTS:
            CHAT_BLACKLISTS[new_key] = CHAT_BLACKLISTS.pop(old_key)
        else:
            CHAT_BLACKLISTS.pop(old_key, None)

        if moved_setting and old_key in CHAT_SETTINGS_BLACKLISTS:
            CHAT_SETTINGS_BLACKLISTS[new_key] = CHAT_SETTINGS_BLACKLISTS.pop(old_key)
        else:
            CHAT_SETTINGS_BLACKLISTS.pop(old_key, None)
