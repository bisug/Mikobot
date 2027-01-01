import threading
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, Column, DateTime, UnicodeText, select

from Database.sql import BASE, SESSION, unit_of_work_guard


class AFK(BASE):
    __tablename__ = "afk_user"

    user_id = Column(BigInteger, primary_key=True)
    is_afk = Column(Boolean)
    reason = Column(UnicodeText)
    time = Column(DateTime)

    def __init__(self, user_id: int, reason: str = "", is_afk: bool = True):
        self.user_id = user_id
        self.reason = reason
        self.is_afk = is_afk
        self.time = datetime.now()

    def __repr__(self):
        return f"afk_status for {self.user_id}"


INSERTION_LOCK = threading.RLock()

AFK_USERS = {}


def is_afk(user_id):
    return user_id in AFK_USERS


@unit_of_work_guard
def check_afk_status(user_id):
    try:
        return SESSION.get(AFK, user_id)
    finally:
        SESSION.close()


@unit_of_work_guard
def set_afk(user_id, reason=""):
    with INSERTION_LOCK:
        curr = SESSION.get(AFK, user_id)
        if not curr:
            curr = AFK(user_id, reason, True)
        else:
            curr.is_afk = True

        AFK_USERS[user_id] = {"reason": reason, "time": curr.time}

        SESSION.add(curr)
        SESSION.commit()


@unit_of_work_guard
def rm_afk(user_id):
    with INSERTION_LOCK:
        curr = SESSION.get(AFK, user_id)
        if curr:
            if user_id in AFK_USERS:
                del AFK_USERS[user_id]

            SESSION.delete(curr)
            SESSION.commit()
            return True

        SESSION.close()
        return False


def __load_afk_users():
    global AFK_USERS
    if SESSION is None:
        return
    try:
        all_afk = SESSION.scalars(select(AFK)).all()
        AFK_USERS = {
            user.user_id: {"reason": user.reason, "time": user.time}
            for user in all_afk
            if user.is_afk
        }
    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load afk_sql data")
    finally:
        SESSION.close()
