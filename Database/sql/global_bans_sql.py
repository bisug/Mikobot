import threading

from sqlalchemy import BigInteger, Boolean, Column, String, UnicodeText, select

from Database.sql import BASE, SESSION, unit_of_work_guard


class GloballyBannedUsers(BASE):
    __tablename__ = "gbans"
    user_id = Column(BigInteger, primary_key=True)
    name = Column(UnicodeText, nullable=False)
    reason = Column(UnicodeText)

    def __init__(self, user_id, name, reason=None):
        self.user_id = user_id
        # The column is NOT NULL and Telegram sends no name for a user that
        # never set one, so the raw value could not be stored.
        self.name = name or str(user_id)
        self.reason = reason

    def __repr__(self):
        return f"<GBanned User {self.name} ({self.user_id})>"

    def to_dict(self):
        return {"user_id": self.user_id, "name": self.name, "reason": self.reason}


class GbanSettings(BASE):
    __tablename__ = "gban_settings"
    chat_id = Column(String, primary_key=True)
    setting = Column(Boolean, default=True, nullable=False)

    def __init__(self, chat_id, enabled):
        self.chat_id = str(chat_id)
        self.setting = enabled

    def __repr__(self):
        return f"<Gban setting {self.chat_id} ({self.setting})>"


GBANNED_USERS_LOCK = threading.RLock()
GBAN_SETTING_LOCK = threading.RLock()
GBANNED_LIST = set()
GBANSTAT_LIST = set()


@unit_of_work_guard
def gban_user(user_id, name, reason=None):
    with GBANNED_USERS_LOCK:
        user = SESSION.get(GloballyBannedUsers, user_id)
        if not user:
            user = GloballyBannedUsers(user_id, name, reason)
        else:
            user.name = name
            user.reason = reason

        SESSION.merge(user)
        SESSION.commit()
        GBANNED_LIST.add(int(user_id))


@unit_of_work_guard
def update_gban_reason(user_id, name, reason=None):
    with GBANNED_USERS_LOCK:
        user = SESSION.get(GloballyBannedUsers, user_id)
        if not user:
            return None
        old_reason = user.reason
        user.name = name
        user.reason = reason

        SESSION.merge(user)
        SESSION.commit()
        return old_reason


@unit_of_work_guard
def ungban_user(user_id):
    with GBANNED_USERS_LOCK:
        user = SESSION.get(GloballyBannedUsers, user_id)
        if user:
            SESSION.delete(user)

        SESSION.commit()
        GBANNED_LIST.discard(int(user_id))


def is_user_gbanned(user_id):
    return user_id in GBANNED_LIST


@unit_of_work_guard
def get_gbanned_user(user_id):
    try:
        return SESSION.get(GloballyBannedUsers, user_id)
    finally:
        SESSION.close()


@unit_of_work_guard
def get_gban_list():
    try:
        return [x.to_dict() for x in SESSION.scalars(select(GloballyBannedUsers)).all()]
    finally:
        SESSION.close()


@unit_of_work_guard
def enable_gbans(chat_id):
    with GBAN_SETTING_LOCK:
        chat = SESSION.get(GbanSettings, str(chat_id))
        if not chat:
            chat = GbanSettings(chat_id, True)

        chat.setting = True
        SESSION.add(chat)
        SESSION.commit()
        if str(chat_id) in GBANSTAT_LIST:
            GBANSTAT_LIST.remove(str(chat_id))


@unit_of_work_guard
def disable_gbans(chat_id):
    with GBAN_SETTING_LOCK:
        chat = SESSION.get(GbanSettings, str(chat_id))
        if not chat:
            chat = GbanSettings(chat_id, False)

        chat.setting = False
        SESSION.add(chat)
        SESSION.commit()
        GBANSTAT_LIST.add(str(chat_id))


def does_chat_gban(chat_id):
    return str(chat_id) not in GBANSTAT_LIST


def num_gbanned_users():
    return len(GBANNED_LIST)


def __load_gbanned_userid_list():
    global GBANNED_LIST
    if SESSION is None:
        return
    try:
        GBANNED_LIST = {
            x.user_id for x in SESSION.scalars(select(GloballyBannedUsers)).all()
        }
    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load global_bans_sql data")
    finally:
        SESSION.close()


def __load_gban_stat_list():
    global GBANSTAT_LIST
    if SESSION is None:
        return
    try:
        GBANSTAT_LIST = {
            x.chat_id
            for x in SESSION.scalars(select(GbanSettings)).all()
            if not x.setting
        }
    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load global_bans_sql data")
    finally:
        SESSION.close()


@unit_of_work_guard
def migrate_chat(old_chat_id, new_chat_id):
    with GBAN_SETTING_LOCK:
        old = str(old_chat_id)
        new = str(new_chat_id)
        chat = SESSION.get(GbanSettings, old)
        if chat:
            target = SESSION.get(GbanSettings, new)
            if target:
                setting = target.setting
                SESSION.delete(chat)
            else:
                setting = chat.setting
                chat.chat_id = new
                SESSION.add(chat)
            GBANSTAT_LIST.discard(old)
            GBANSTAT_LIST.discard(new)
            if not setting:
                GBANSTAT_LIST.add(new)

        SESSION.commit()
