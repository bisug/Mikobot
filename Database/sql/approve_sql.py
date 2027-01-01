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
from time import monotonic

from cachetools import TTLCache
from sqlalchemy import BigInteger, Column, String, UnicodeText, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from Database.sql import (
    BASE,
    SESSION,
    ensure_columns,
    run_migration,
    unit_of_work_guard,
)


class Approvals(BASE):
    __tablename__ = "approval"
    chat_id = Column(String, primary_key=True)
    user_id = Column(BigInteger, primary_key=True)
    reason = Column(UnicodeText, default="")

    def __init__(self, chat_id, user_id, reason=""):
        self.chat_id = str(chat_id)
        self.user_id = user_id
        self.reason = reason or ""

    def __repr__(self):
        return f"<ᴀᴘᴘʀᴏᴠᴇ {self.user_id}>"


def _ensure_columns() -> None:
    ensure_columns("approval", Approvals)


run_migration(_ensure_columns)


APPROVE_INSERTION_LOCK = threading.RLock()

# is_approved runs once per message from antiflood, the blacklist, locks and
# warn filters, so the same row was read four times per update. Both hits and
# misses are cached with a short TTL to prevent repeated DB round trips for
# regular (unapproved) users on every message.
APPROVED_TTL = 30.0
APPROVED = TTLCache(maxsize=16384, ttl=APPROVED_TTL, timer=monotonic)


def _approval_key(chat_id, user_id):
    return str(chat_id), int(user_id)


def _remember_approved(key, approved: bool = True) -> None:
    # TTLCache is not thread safe and the helpers run on reused worker threads.
    with APPROVE_INSERTION_LOCK:
        APPROVED[key] = approved


APPROVE_INSERT = pg_insert(Approvals.__table__)


@unit_of_work_guard
def approve(chat_id, user_id, reason=""):
    key = _approval_key(chat_id, user_id)
    with APPROVE_INSERTION_LOCK:
        stmt = APPROVE_INSERT.values(
            chat_id=key[0], user_id=key[1], reason=reason or ""
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["chat_id", "user_id"],
            set_={"reason": stmt.excluded.reason},
        )
        SESSION.execute(stmt)
        SESSION.commit()
    _remember_approved(key, True)


@unit_of_work_guard
def is_approved(chat_id, user_id):
    key = _approval_key(chat_id, user_id)
    with APPROVE_INSERTION_LOCK:
        if key in APPROVED:
            return APPROVED[key]
    try:
        row = SESSION.get(Approvals, key)
        val = bool(row)
        with APPROVE_INSERTION_LOCK:
            if key in APPROVED:
                return APPROVED[key]
            APPROVED[key] = val
        return val
    finally:
        SESSION.close()


@unit_of_work_guard
def get_approval(chat_id, user_id):
    key = _approval_key(chat_id, user_id)
    try:
        return SESSION.get(Approvals, key)
    finally:
        SESSION.close()


@unit_of_work_guard
def disapprove(chat_id, user_id):
    key = _approval_key(chat_id, user_id)
    with APPROVE_INSERTION_LOCK:
        disapprove_user = SESSION.get(Approvals, key)
        APPROVED[key] = False
        if disapprove_user:
            SESSION.delete(disapprove_user)
            SESSION.commit()
            return True
        else:
            SESSION.close()
            return False


@unit_of_work_guard
def list_approved(chat_id):
    try:
        return SESSION.scalars(
            select(Approvals)
            .where(Approvals.chat_id == str(chat_id))
            .order_by(Approvals.user_id.asc())
        ).all()
    finally:
        SESSION.close()


@unit_of_work_guard
def migrate_chat(old_chat_id, new_chat_id):
    with APPROVE_INSERTION_LOCK:
        rows = SESSION.scalars(
            select(Approvals).where(Approvals.chat_id == str(old_chat_id))
        ).all()
        for row in rows:
            row.chat_id = str(new_chat_id)
        SESSION.commit()
        for key in [key for key in APPROVED if key[0] == str(old_chat_id)]:
            APPROVED.pop(key, None)
