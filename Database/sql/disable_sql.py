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

from sqlalchemy import Column, String, UnicodeText, distinct, func, select

from Database.sql import BASE, SESSION, unit_of_work_guard


class Disable(BASE):
    __tablename__ = "disabled_commands"
    chat_id = Column(String, primary_key=True)
    command = Column(UnicodeText, primary_key=True)

    def __init__(self, chat_id, command):
        self.chat_id = chat_id
        self.command = command

    def __repr__(self):
        return f"ᴅɪsᴀʙʟᴇᴅ ᴄᴍᴅ {self.command} in {self.chat_id}"


DISABLE_INSERTION_LOCK = threading.RLock()

DISABLED = {}


@unit_of_work_guard
def disable_command(chat_id, disable):
    with DISABLE_INSERTION_LOCK:
        disabled = SESSION.get(Disable, (str(chat_id), disable))

        if not disabled:
            DISABLED.setdefault(str(chat_id), set()).add(disable)

            disabled = Disable(str(chat_id), disable)
            SESSION.add(disabled)
            SESSION.commit()
            return True

        SESSION.close()
        return False


@unit_of_work_guard
def enable_command(chat_id, enable):
    with DISABLE_INSERTION_LOCK:
        disabled = SESSION.get(Disable, (str(chat_id), enable))

        if disabled:
            if enable in DISABLED.get(str(chat_id), set()):
                DISABLED.setdefault(str(chat_id), set()).remove(enable)

            SESSION.delete(disabled)
            SESSION.commit()
            return True

        SESSION.close()
        return False


def is_command_disabled(chat_id, cmd):
    return str(cmd).lower() in DISABLED.get(str(chat_id), set())


def get_all_disabled(chat_id):
    return DISABLED.get(str(chat_id), set())


@unit_of_work_guard
def num_chats():
    try:
        return SESSION.scalar(select(func.count(distinct(Disable.chat_id))))
    finally:
        SESSION.close()


@unit_of_work_guard
def num_disabled():
    try:
        return SESSION.scalar(select(func.count()).select_from(Disable))
    finally:
        SESSION.close()


@unit_of_work_guard
def migrate_chat(old_chat_id, new_chat_id):
    old_key = str(old_chat_id)
    new_key = str(new_chat_id)
    with DISABLE_INSERTION_LOCK:
        chats = SESSION.scalars(select(Disable).where(Disable.chat_id == old_key)).all()
        for chat in chats:
            chat.chat_id = new_key
            SESSION.add(chat)

        if old_key in DISABLED:
            DISABLED[new_key] = DISABLED.pop(old_key)
        else:
            DISABLED.pop(old_key, None)

        SESSION.commit()


def __load_disabled_commands():
    global DISABLED
    if SESSION is None:
        return
    try:
        all_chats = SESSION.scalars(select(Disable)).all()
        for chat in all_chats:
            DISABLED.setdefault(chat.chat_id, set()).add(chat.command)

    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load disable_sql data")
    finally:
        SESSION.close()
