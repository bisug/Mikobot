"""
MIT License

Copyright (c) 2022 Aʙɪsʜɴᴏ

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

# chat_ids are stored as strings because the integer form is too large for the database column.
import threading

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    ForeignKeyConstraint,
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
    ensure_index,
    run_migration,
    unit_of_work_guard,
)
from Mikobot.plugins.helper_funcs.msg_types import Types


class Notes(BASE):
    __tablename__ = "notes"
    chat_id = Column(String, primary_key=True)
    name = Column(UnicodeText, primary_key=True)
    value = Column(UnicodeText, nullable=False)
    file = Column(UnicodeText)
    # is_reply and has_buttons were never written: nothing set is_reply, so the
    # branch that read it never ran, and has_buttons was read by nobody.
    msgtype = Column(BigInteger, default=Types.BUTTON_TEXT.value)

    def __init__(self, chat_id, name, value, msgtype, file=None):
        self.chat_id = str(chat_id)
        self.name = name
        self.value = value
        self.msgtype = msgtype
        self.file = file

    def __repr__(self):
        return f"<ɴᴏᴛᴇ {self.name}>"


class Buttons(BASE):
    __tablename__ = "note_urls"
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    chat_id = Column(String, primary_key=True)
    note_name = Column(UnicodeText, primary_key=True)
    name = Column(UnicodeText, nullable=False)
    url = Column(UnicodeText, nullable=False)
    same_line = Column(Boolean, default=False)
    style = Column(String(16), nullable=True)
    __table_args__ = (
        ForeignKeyConstraint(
            ["chat_id", "note_name"],
            ["notes.chat_id", "notes.name"],
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
    )

    def __init__(self, chat_id, note_name, name, url, same_line=False, style=None):
        self.chat_id = str(chat_id)
        self.note_name = note_name
        self.name = name
        self.url = url
        self.same_line = same_line
        self.style = style


def _ensure_columns() -> None:
    ensure_columns("note_urls", Buttons)


run_migration(_ensure_columns)


# get_note and rm_note compare lower(name), which the (chat_id, name) primary
# key cannot serve because the function breaks the ordering.
ensure_index("notes_name_lower_idx", "notes", "chat_id, lower(name)")

# The buttons of a note are replaced as a set, so one note cannot hold two
# buttons with the same name.
ensure_index("note_urls_uc", "note_urls", "chat_id, note_name, name", unique=True)

NOTES_INSERTION_LOCK = threading.RLock()
BUTTONS_INSERTION_LOCK = threading.RLock()


@unit_of_work_guard
def add_note_to_db(chat_id, note_name, note_data, msgtype, buttons=None, file=None):
    if not buttons:
        buttons = []

    with NOTES_INSERTION_LOCK:
        prev = SESSION.get(Notes, (str(chat_id), note_name))
        if prev:
            with BUTTONS_INSERTION_LOCK:
                prev_buttons = SESSION.scalars(
                    select(Buttons).where(
                        Buttons.chat_id == str(chat_id),
                        Buttons.note_name == note_name,
                    )
                ).all()
                for btn in prev_buttons:
                    SESSION.delete(btn)
            SESSION.delete(prev)
        note = Notes(
            str(chat_id),
            note_name,
            note_data or "",
            msgtype=msgtype.value,
            file=file,
        )
        SESSION.add(note)
        for btn in buttons:
            b_name, url, same_line, *style_opt = btn
            style = style_opt[0] if style_opt else None
            SESSION.add(
                Buttons(chat_id, note_name, b_name, url, same_line, style=style)
            )
        SESSION.commit()


@unit_of_work_guard
def get_note(chat_id, note_name):
    try:
        return SESSION.scalars(
            select(Notes).where(
                func.lower(Notes.name) == note_name, Notes.chat_id == str(chat_id)
            )
        ).first()
    finally:
        SESSION.close()


@unit_of_work_guard
def rm_note(chat_id, note_name):
    with NOTES_INSERTION_LOCK:
        note = SESSION.scalars(
            select(Notes).where(
                func.lower(Notes.name) == note_name, Notes.chat_id == str(chat_id)
            )
        ).first()
        if note:
            with BUTTONS_INSERTION_LOCK:
                buttons = SESSION.scalars(
                    select(Buttons).where(
                        Buttons.chat_id == str(chat_id),
                        Buttons.note_name == note_name,
                    )
                ).all()
                for btn in buttons:
                    SESSION.delete(btn)

            SESSION.delete(note)
            SESSION.commit()
            return True
        SESSION.close()
        return False


@unit_of_work_guard
def get_all_chat_notes(chat_id):
    try:
        return SESSION.scalars(
            select(Notes)
            .where(Notes.chat_id == str(chat_id))
            .order_by(Notes.name.asc())
        ).all()
    finally:
        SESSION.close()


@unit_of_work_guard
def add_note_button_to_db(chat_id, note_name, b_name, url, same_line, style=None):
    with BUTTONS_INSERTION_LOCK:
        button = Buttons(chat_id, note_name, b_name, url, same_line, style=style)
        SESSION.add(button)
        SESSION.commit()


@unit_of_work_guard
def get_buttons(chat_id, note_name):
    try:
        return SESSION.scalars(
            select(Buttons)
            .where(Buttons.chat_id == str(chat_id), Buttons.note_name == note_name)
            .order_by(Buttons.id)
        ).all()
    finally:
        SESSION.close()


@unit_of_work_guard
def num_notes():
    try:
        return SESSION.scalar(select(func.count()).select_from(Notes))
    finally:
        SESSION.close()


@unit_of_work_guard
def num_chats():
    try:
        return SESSION.scalar(select(func.count(distinct(Notes.chat_id))))
    finally:
        SESSION.close()


@unit_of_work_guard
def migrate_chat(old_chat_id, new_chat_id):
    with NOTES_INSERTION_LOCK:
        chat_notes = SESSION.scalars(
            select(Notes).where(Notes.chat_id == str(old_chat_id))
        ).all()
        for note in chat_notes:
            note.chat_id = str(new_chat_id)

        with BUTTONS_INSERTION_LOCK:
            chat_buttons = SESSION.scalars(
                select(Buttons).where(Buttons.chat_id == str(old_chat_id))
            ).all()
            for btn in chat_buttons:
                btn.chat_id = str(new_chat_id)

        SESSION.commit()
