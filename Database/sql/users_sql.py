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
    Column,
    ForeignKey,
    String,
    UnicodeText,
    UniqueConstraint,
    func,
    select,
)
from sqlalchemy.exc import IntegrityError

from Database.sql import BASE, SESSION, ensure_index, unit_of_work_guard


class Users(BASE):
    __tablename__ = "users"
    user_id = Column(BigInteger, primary_key=True)
    username = Column(UnicodeText)

    def __init__(self, user_id, username=None):
        self.user_id = user_id
        self.username = username

    def __repr__(self):
        return f"<ᴜsᴇʀ {self.username} ({self.user_id})>"


class Chats(BASE):
    __tablename__ = "chats"
    chat_id = Column(String, primary_key=True)
    chat_name = Column(UnicodeText, nullable=False)

    def __init__(self, chat_id, chat_name):
        self.chat_id = str(chat_id)
        self.chat_name = chat_name

    def __repr__(self):
        return f"<ᴄʜᴀᴛ {self.chat_name} ({self.chat_id})>"


class ChatMembers(BASE):
    __tablename__ = "chat_members"
    priv_chat_id = Column(BigInteger, primary_key=True)
    chat = Column(
        String,
        ForeignKey("chats.chat_id", onupdate="CASCADE", ondelete="CASCADE"),
        nullable=False,
    )
    user = Column(
        BigInteger,
        ForeignKey("users.user_id", onupdate="CASCADE", ondelete="CASCADE"),
        nullable=False,
    )
    __table_args__ = (UniqueConstraint("chat", "user", name="_chat_members_uc"),)

    def __init__(self, chat, user):
        self.chat = chat
        self.user = user

    def __repr__(self):
        return f"<ᴄʜᴀᴛ ᴜsᴇʀ {self.user.username} ({self.user.user_id}) ɪɴ ᴄʜᴀᴛ {self.chat.chat_name} ({self.chat.chat_id})>"


# get_user_com_chats and get_user_num_chats filter on the user column, which the
# (chat, user) unique index cannot serve on its own. get_userid_by_name compares
# lower(username), which no index on username serves.
ensure_index("chat_members_user_idx", "chat_members", '"user"')
ensure_index("users_username_lower_idx", "users", "lower(username)")

INSERTION_LOCK = threading.RLock()


@unit_of_work_guard
def ensure_bot_in_db():
    from Mikobot import BOT_ID, BOT_USERNAME

    with INSERTION_LOCK:
        bot = Users(BOT_ID, BOT_USERNAME)
        SESSION.merge(bot)
        SESSION.commit()


@unit_of_work_guard
def update_user(user_id, username, chat_id=None, chat_name=None):
    uid = int(user_id)
    user = SESSION.get(Users, uid)
    if not user:
        user = Users(uid, username)
        SESSION.add(user)
    else:
        user.username = username

    if not chat_id or not chat_name:
        try:
            SESSION.commit()
        except IntegrityError:
            SESSION.rollback()
        return

    cid = str(chat_id)
    chat = SESSION.get(Chats, cid)
    if not chat:
        chat = Chats(cid, chat_name)
        SESSION.add(chat)
    else:
        chat.chat_name = chat_name

    member = SESSION.scalars(
        select(ChatMembers.priv_chat_id).where(
            ChatMembers.chat == cid, ChatMembers.user == uid
        )
    ).first()
    if not member:
        chat_member = ChatMembers(cid, uid)
        SESSION.add(chat_member)

    try:
        SESSION.commit()
    except IntegrityError:
        SESSION.rollback()


@unit_of_work_guard
def get_userid_by_name(username):
    try:
        return SESSION.scalars(
            select(Users).where(func.lower(Users.username) == username.lower())
        ).all()
    finally:
        SESSION.close()


@unit_of_work_guard
def get_name_by_userid(user_id):
    try:
        return SESSION.get(Users, int(user_id))
    finally:
        SESSION.close()


@unit_of_work_guard
def get_chat_members(chat_id):
    try:
        return SESSION.scalars(
            select(ChatMembers).where(ChatMembers.chat == str(chat_id))
        ).all()
    finally:
        SESSION.close()


@unit_of_work_guard
def get_all_chats():
    try:
        return SESSION.scalars(select(Chats)).all()
    finally:
        SESSION.close()


@unit_of_work_guard
def get_all_users():
    try:
        return SESSION.scalars(select(Users)).all()
    finally:
        SESSION.close()


@unit_of_work_guard
def get_all_user_ids():
    """Every user id, without hydrating a row per user for a broadcast."""
    try:
        return SESSION.scalars(select(Users.user_id)).all()
    finally:
        SESSION.close()


@unit_of_work_guard
def get_all_chat_ids():
    """Every chat id, without hydrating a row per chat for a broadcast."""
    try:
        return SESSION.scalars(select(Chats.chat_id)).all()
    finally:
        SESSION.close()


@unit_of_work_guard
def get_user_num_chats(user_id):
    try:
        return SESSION.scalar(
            select(func.count())
            .select_from(ChatMembers)
            .where(ChatMembers.user == int(user_id))
        )
    finally:
        SESSION.close()


@unit_of_work_guard
def get_user_com_chats(user_id):
    try:
        chat_members = SESSION.scalars(
            select(ChatMembers).where(ChatMembers.user == int(user_id))
        ).all()
        return [i.chat for i in chat_members]
    finally:
        SESSION.close()


@unit_of_work_guard
def num_chats():
    try:
        return SESSION.scalar(select(func.count()).select_from(Chats))
    finally:
        SESSION.close()


@unit_of_work_guard
def num_users():
    try:
        return SESSION.scalar(select(func.count()).select_from(Users))
    finally:
        SESSION.close()


@unit_of_work_guard
def migrate_chat(old_chat_id, new_chat_id):
    with INSERTION_LOCK:
        chat = SESSION.get(Chats, str(old_chat_id))
        if chat:
            chat.chat_id = str(new_chat_id)

        chat_members = SESSION.scalars(
            select(ChatMembers).where(ChatMembers.chat == str(old_chat_id))
        ).all()
        for member in chat_members:
            member.chat = str(new_chat_id)
        SESSION.commit()


@unit_of_work_guard
def rem_chat(chat_id):
    with INSERTION_LOCK:
        chat = SESSION.get(Chats, str(chat_id))
        if chat:
            SESSION.delete(chat)
            SESSION.commit()
        else:
            SESSION.close()
