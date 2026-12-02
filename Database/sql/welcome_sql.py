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

import random
import threading

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    ForeignKey,
    Integer,
    String,
    UnicodeText,
    inspect,
    select,
    text,
)

from Database.sql import (
    BASE,
    ENGINE,
    SESSION,
    ensure_columns,
    ensure_index,
    run_migration,
    unit_of_work_guard,
)
from Mikobot.plugins.helper_funcs.msg_types import Types

DEFAULT_WELCOME = "ʜᴇʏ {first}, ʜᴏᴡ ᴀʀᴇ ʏᴏᴜ?"
DEFAULT_GOODBYE = "ɴɪᴄᴇ ᴋɴᴏᴡɪɴɢ ʏᴀ!"

DEFAULT_WELCOME_MESSAGES = [
    "{first} ɪs ʜᴇʀᴇ!",  # Discord welcome messages copied
    "ʀᴇᴀᴅʏ ᴘʟᴀʏᴇʀ {first}",
    "ᴡᴇʟᴄᴏᴍᴇ ʙʀᴏ {first}",
]

DEFAULT_GOODBYE_MESSAGES = [
    "{first} ᴡɪʟʟ ʙᴇ ᴍɪssᴇᴅ.",
    "{first} ᴡʜᴇɴ ʙᴀᴄᴋ ?.",
]


class Welcome(BASE):
    __tablename__ = "welcome_pref"
    chat_id = Column(String, primary_key=True)
    should_welcome = Column(Boolean, default=True)
    should_goodbye = Column(Boolean, default=True)
    custom_content = Column(UnicodeText, default=None)

    custom_welcome = Column(
        UnicodeText, default=lambda: random.choice(DEFAULT_WELCOME_MESSAGES)
    )
    welcome_type = Column(Integer, default=Types.TEXT.value)

    custom_leave = Column(
        UnicodeText, default=lambda: random.choice(DEFAULT_GOODBYE_MESSAGES)
    )
    leave_type = Column(Integer, default=Types.TEXT.value)

    clean_welcome = Column(BigInteger)
    # The message id of the last welcome message, and the switch that says
    # whether old welcomes are deleted at all. One column held both before:
    # the switch was stored as 1, and the reader then took 1 for a message id
    # and asked the bot to delete message 1 of the chat.
    clean_welcome_enabled = Column(Boolean, nullable=False, default=False)

    def __init__(self, chat_id, should_welcome=True, should_goodbye=True):
        self.chat_id = chat_id
        self.should_welcome = should_welcome
        self.should_goodbye = should_goodbye

    def __repr__(self):
        return f"<ᴄʜᴀᴛ {self.chat_id} sʜᴏᴜʟᴅ sʜᴏᴜʟᴅ ɴᴇᴡ ᴜsᴇʀs: {self.should_welcome}>"


class WelcomeButtons(BASE):
    __tablename__ = "welcome_urls"
    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(
        String,
        ForeignKey("welcome_pref.chat_id", onupdate="CASCADE", ondelete="CASCADE"),
        primary_key=True,
    )
    name = Column(UnicodeText, nullable=False)
    url = Column(UnicodeText, nullable=False)
    same_line = Column(Boolean, default=False)
    style = Column(String(16), nullable=True)

    def __init__(self, chat_id, name, url, same_line=False, style=None):
        self.chat_id = str(chat_id)
        self.name = name
        self.url = url
        self.same_line = same_line
        self.style = style


class GoodbyeButtons(BASE):
    __tablename__ = "leave_urls"
    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(
        String,
        ForeignKey("welcome_pref.chat_id", onupdate="CASCADE", ondelete="CASCADE"),
        primary_key=True,
    )
    name = Column(UnicodeText, nullable=False)
    url = Column(UnicodeText, nullable=False)
    same_line = Column(Boolean, default=False)
    style = Column(String(16), nullable=True)

    def __init__(self, chat_id, name, url, same_line=False, style=None):
        self.chat_id = str(chat_id)
        self.name = name
        self.url = url
        self.same_line = same_line
        self.style = style


def _ensure_button_columns() -> None:
    ensure_columns("welcome_urls", WelcomeButtons)
    ensure_columns("leave_urls", GoodbyeButtons)


run_migration(_ensure_button_columns)


class WelcomeMute(BASE):
    __tablename__ = "welcome_mutes"
    chat_id = Column(String, primary_key=True)
    # "off", "soft" or "strong". The column used to hold a Python False, which
    # PostgreSQL refuses to store in a text column.
    welcomemutes = Column(String(16), default="off")

    def __init__(self, chat_id, welcomemutes):
        self.chat_id = str(chat_id)
        self.welcomemutes = welcomemutes


class WelcomeMuteUsers(BASE):
    __tablename__ = "human_checks"
    user_id = Column(BigInteger, primary_key=True)
    chat_id = Column(String, primary_key=True)
    human_check = Column(Boolean, nullable=False, default=False)

    def __init__(self, user_id, chat_id, human_check):
        self.user_id = user_id
        self.chat_id = str(chat_id)
        self.human_check = human_check


class CleanServiceSetting(BASE):
    __tablename__ = "clean_service"
    chat_id = Column(String, primary_key=True)
    clean_service = Column(Boolean, default=True)
    # Comma separated service types to remove, e.g. "join,leave,pin". An empty
    # value keeps the original all-or-nothing behaviour, so a chat that has
    # never used /cleanservice <type> is unaffected by this column.
    service_types = Column(UnicodeText, default="")

    def __init__(self, chat_id):
        self.chat_id = str(chat_id)
        self.service_types = ""

    def __repr__(self):
        return f"<ᴄʜᴀᴛ ᴜsᴇᴅ ᴄʟᴇᴀɴ sᴇʀᴠɪᴄᴇ ({self.chat_id})>"


class RaidMode(BASE):
    __tablename__ = "raid_mode"
    chat_id = Column(String, primary_key=True)
    status = Column(Boolean, default=False)
    time = Column(BigInteger, default=21600)
    acttime = Column(BigInteger, default=3600)

    def __init__(self, chat_id, status, time, acttime):
        self.chat_id = str(chat_id)
        self.status = status
        self.time = time
        self.acttime = acttime


def _ensure_clean_service_columns() -> None:
    """Add service_types to a clean_service table made by an older build."""
    if ENGINE is None:
        return
    inspector = inspect(ENGINE)
    if "clean_service" not in inspector.get_table_names():
        return
    present = {c["name"] for c in inspector.get_columns("clean_service")}
    if "service_types" in present:
        return
    with ENGINE.begin() as connection:
        connection.execute(
            text(
                'ALTER TABLE clean_service ADD COLUMN "service_types" '
                f"{CleanServiceSetting.__table__.c.service_types.type.compile(dialect=ENGINE.dialect)}"
            )
        )


run_migration(_ensure_clean_service_columns)


def _ensure_welcome_pref_columns() -> None:
    """Split the clean welcome switch out of the message id column.

    The switch used to live in welcome_pref.clean_welcome as 1 and 0, and the
    message id in the same column. A row that holds a message id is a chat
    that had the switch on, so the switch is read back from "the column is
    not zero".
    """
    if ENGINE is None:
        return
    inspector = inspect(ENGINE)
    if "welcome_pref" not in inspector.get_table_names():
        return
    present = {c["name"] for c in inspector.get_columns("welcome_pref")}
    with ENGINE.begin() as connection:
        if "clean_welcome_enabled" not in present:
            connection.execute(
                text(
                    'ALTER TABLE welcome_pref ADD COLUMN "clean_welcome_enabled" '
                    "BOOLEAN NOT NULL DEFAULT FALSE"
                )
            )
            connection.execute(
                text(
                    'UPDATE welcome_pref SET "clean_welcome_enabled" = TRUE '
                    'WHERE "clean_welcome" IS NOT NULL AND "clean_welcome" <> 0'
                )
            )


run_migration(_ensure_welcome_pref_columns)

# The buttons of a chat are replaced as a set, so one chat cannot hold two
# buttons with the same name.
ensure_index("welcome_urls_uc", "welcome_urls", "chat_id, name", unique=True)
ensure_index("leave_urls_uc", "leave_urls", "chat_id, name", unique=True)
# clean_human_checks filters on chat_id, which the (user_id, chat_id) primary
# key cannot serve without a full table scan.
ensure_index("human_checks_chat_id_idx", "human_checks", "chat_id")

INSERTION_LOCK = threading.RLock()
WELC_BTN_LOCK = threading.RLock()
LEAVE_BTN_LOCK = threading.RLock()
WM_LOCK = threading.RLock()
CS_LOCK = threading.RLock()
RAID_LOCK = threading.RLock()


@unit_of_work_guard
def welcome_mutes(chat_id):
    try:
        welcomemutes = SESSION.get(WelcomeMute, str(chat_id))
        if welcomemutes:
            return welcomemutes.welcomemutes
        return "off"
    finally:
        SESSION.close()


@unit_of_work_guard
def set_welcome_mutes(chat_id, welcomemutes):
    """Store the mute mode: "off", "soft" or "strong".

    The caller used to pass a Python False for "off", which PostgreSQL refuses
    to store in a text column, so the command that turned the mute off failed.
    """
    mode = str(welcomemutes).lower()
    if mode not in ("soft", "strong"):
        mode = "off"
    with WM_LOCK:
        welcome_m = SESSION.get(WelcomeMute, str(chat_id))
        if welcome_m is None:
            welcome_m = WelcomeMute(str(chat_id), mode)
            SESSION.add(welcome_m)
        else:
            welcome_m.welcomemutes = mode
        SESSION.commit()


@unit_of_work_guard
def set_human_checks(user_id, chat_id):
    with INSERTION_LOCK:
        human_check = SESSION.get(WelcomeMuteUsers, (user_id, str(chat_id)))
        if not human_check:
            human_check = WelcomeMuteUsers(user_id, str(chat_id), True)

        else:
            human_check.human_check = True

        SESSION.add(human_check)
        SESSION.commit()

        return human_check


@unit_of_work_guard
def get_human_checks(user_id, chat_id):
    try:
        human_check = SESSION.get(WelcomeMuteUsers, (user_id, str(chat_id)))
        if not human_check:
            return None
        human_check = human_check.human_check
        return human_check
    finally:
        SESSION.close()


@unit_of_work_guard
def remove_human_check(user_id, chat_id):
    """Remove a solved human check entry for a user in a chat."""
    with INSERTION_LOCK:
        human_check = SESSION.get(WelcomeMuteUsers, (user_id, str(chat_id)))
        if human_check:
            SESSION.delete(human_check)
            SESSION.commit()
            return True
        return False


@unit_of_work_guard
def clean_human_checks(chat_id):
    """Remove all human check entries for a chat."""
    with INSERTION_LOCK:
        checks = SESSION.scalars(
            select(WelcomeMuteUsers).where(WelcomeMuteUsers.chat_id == str(chat_id))
        ).all()
        for check in checks:
            SESSION.delete(check)
        if checks:
            SESSION.commit()
        return len(checks)


@unit_of_work_guard
def get_welc_pref(chat_id):
    welc = SESSION.get(Welcome, str(chat_id))
    SESSION.close()
    if welc:
        return (
            welc.should_welcome,
            welc.custom_welcome,
            welc.custom_content,
            welc.welcome_type,
        )

    else:
        return True, DEFAULT_WELCOME, None, Types.TEXT


@unit_of_work_guard
def get_gdbye_pref(chat_id):
    welc = SESSION.get(Welcome, str(chat_id))
    SESSION.close()
    if welc:
        return welc.should_goodbye, welc.custom_leave, welc.leave_type
    else:
        return True, DEFAULT_GOODBYE, Types.TEXT


@unit_of_work_guard
def set_clean_welcome(chat_id, clean_welcome):
    """Remember the message id of the welcome message that was just sent."""
    with INSERTION_LOCK:
        curr = SESSION.get(Welcome, str(chat_id))
        if not curr:
            curr = Welcome(str(chat_id))

        curr.clean_welcome = int(clean_welcome)

        SESSION.add(curr)
        SESSION.commit()


@unit_of_work_guard
def set_clean_welcome_enabled(chat_id, enabled):
    """Turn the deletion of old welcome messages on or off."""
    with INSERTION_LOCK:
        curr = SESSION.get(Welcome, str(chat_id))
        if not curr:
            curr = Welcome(str(chat_id))

        curr.clean_welcome_enabled = bool(enabled)

        SESSION.add(curr)
        SESSION.commit()


@unit_of_work_guard
def is_clean_welcome_enabled(chat_id):
    """True when the chat asked for old welcome messages to be deleted."""
    welc = SESSION.get(Welcome, str(chat_id))
    SESSION.close()

    if welc:
        return bool(welc.clean_welcome_enabled)

    return False


@unit_of_work_guard
def get_clean_pref(chat_id):
    welc = SESSION.get(Welcome, str(chat_id))
    SESSION.close()

    if welc:
        return welc.clean_welcome

    return False


@unit_of_work_guard
def set_welc_preference(chat_id, should_welcome):
    with INSERTION_LOCK:
        curr = SESSION.get(Welcome, str(chat_id))
        if not curr:
            curr = Welcome(str(chat_id), should_welcome=should_welcome)
        else:
            curr.should_welcome = should_welcome

        SESSION.add(curr)
        SESSION.commit()


@unit_of_work_guard
def set_gdbye_preference(chat_id, should_goodbye):
    with INSERTION_LOCK:
        curr = SESSION.get(Welcome, str(chat_id))
        if not curr:
            curr = Welcome(str(chat_id), should_goodbye=should_goodbye)
        else:
            curr.should_goodbye = should_goodbye

        SESSION.add(curr)
        SESSION.commit()


@unit_of_work_guard
def set_custom_welcome(
    chat_id, custom_content, custom_welcome, welcome_type, buttons=None
):
    if buttons is None:
        buttons = []

    with INSERTION_LOCK:
        welcome_settings = SESSION.get(Welcome, str(chat_id))
        if not welcome_settings:
            welcome_settings = Welcome(str(chat_id), True)

        if custom_welcome or custom_content:
            welcome_settings.custom_content = custom_content
            welcome_settings.custom_welcome = custom_welcome
            welcome_settings.welcome_type = welcome_type.value

        else:
            welcome_settings.custom_welcome = DEFAULT_WELCOME
            welcome_settings.welcome_type = Types.TEXT.value

        SESSION.add(welcome_settings)

        with WELC_BTN_LOCK:
            prev_buttons = SESSION.scalars(
                select(WelcomeButtons).where(WelcomeButtons.chat_id == str(chat_id))
            ).all()
            for btn in prev_buttons:
                SESSION.delete(btn)

            for btn in buttons:
                b_name, url, same_line, *style_opt = btn
                style = style_opt[0] if style_opt else None
                # The name and the url are NOT NULL, and a malformed button
                # tuple used to take the whole save down.
                if not b_name or not url:
                    continue
                button = WelcomeButtons(chat_id, b_name, url, same_line, style=style)
                SESSION.add(button)

        SESSION.commit()


@unit_of_work_guard
def set_custom_gdbye(chat_id, custom_goodbye, goodbye_type, buttons=None):
    if buttons is None:
        buttons = []

    with INSERTION_LOCK:
        welcome_settings = SESSION.get(Welcome, str(chat_id))
        if not welcome_settings:
            welcome_settings = Welcome(str(chat_id), True)

        if custom_goodbye:
            welcome_settings.custom_leave = custom_goodbye
            welcome_settings.leave_type = goodbye_type.value

        else:
            welcome_settings.custom_leave = DEFAULT_GOODBYE
            welcome_settings.leave_type = Types.TEXT.value

        SESSION.add(welcome_settings)

        with LEAVE_BTN_LOCK:
            prev_buttons = SESSION.scalars(
                select(GoodbyeButtons).where(GoodbyeButtons.chat_id == str(chat_id))
            ).all()
            for btn in prev_buttons:
                SESSION.delete(btn)

            for btn in buttons:
                b_name, url, same_line, *style_opt = btn
                style = style_opt[0] if style_opt else None
                if not b_name or not url:
                    continue
                button = GoodbyeButtons(chat_id, b_name, url, same_line, style=style)
                SESSION.add(button)

        SESSION.commit()


@unit_of_work_guard
def get_welc_buttons(chat_id):
    try:
        return SESSION.scalars(
            select(WelcomeButtons)
            .where(WelcomeButtons.chat_id == str(chat_id))
            .order_by(WelcomeButtons.id)
        ).all()
    finally:
        SESSION.close()


@unit_of_work_guard
def get_gdbye_buttons(chat_id):
    try:
        return SESSION.scalars(
            select(GoodbyeButtons)
            .where(GoodbyeButtons.chat_id == str(chat_id))
            .order_by(GoodbyeButtons.id)
        ).all()
    finally:
        SESSION.close()


@unit_of_work_guard
def clean_service(chat_id: str | int) -> bool:
    try:
        chat_setting = SESSION.get(CleanServiceSetting, str(chat_id))
        if chat_setting:
            return chat_setting.clean_service
        return False
    finally:
        SESSION.close()


@unit_of_work_guard
def set_clean_service(chat_id: int | str, setting: bool):
    with CS_LOCK:
        chat_setting = SESSION.get(CleanServiceSetting, str(chat_id))
        if not chat_setting:
            chat_setting = CleanServiceSetting(chat_id)

        chat_setting.clean_service = setting
        SESSION.add(chat_setting)
        SESSION.commit()


@unit_of_work_guard
def set_service_types(chat_id: int | str, types_csv: str):
    """Replace the set of service message types this chat deletes."""
    with CS_LOCK:
        chat_setting = SESSION.get(CleanServiceSetting, str(chat_id))
        if not chat_setting:
            chat_setting = CleanServiceSetting(chat_id)
        chat_setting.service_types = types_csv
        SESSION.add(chat_setting)
        SESSION.commit()


@unit_of_work_guard
def get_service_types(chat_id: int | str) -> set:
    try:
        chat_setting = SESSION.get(CleanServiceSetting, str(chat_id))
        raw = getattr(chat_setting, "service_types", "") or ""
        return {part for part in raw.split(",") if part}
    finally:
        SESSION.close()


@unit_of_work_guard
def migrate_chat(old_chat_id, new_chat_id):
    with INSERTION_LOCK:
        chat = SESSION.get(Welcome, str(old_chat_id))
        if chat:
            chat.chat_id = str(new_chat_id)

        with WELC_BTN_LOCK:
            chat_buttons = SESSION.scalars(
                select(WelcomeButtons).where(WelcomeButtons.chat_id == str(old_chat_id))
            ).all()
            for btn in chat_buttons:
                btn.chat_id = str(new_chat_id)

        with LEAVE_BTN_LOCK:
            chat_buttons = SESSION.scalars(
                select(GoodbyeButtons).where(GoodbyeButtons.chat_id == str(old_chat_id))
            ).all()
            for btn in chat_buttons:
                btn.chat_id = str(new_chat_id)

        SESSION.commit()


@unit_of_work_guard
def _ResetRaidOnRestart():
    """Clear pending raid disables after a restart.

    The cron job that would clear them cannot run while the bot is down.
    Called by Database.sql once the tables exist.
    """
    if SESSION is None:
        return
    with RAID_LOCK:
        raid = SESSION.scalars(select(RaidMode)).all()
        for r in raid:
            r.status = False
        SESSION.commit()
