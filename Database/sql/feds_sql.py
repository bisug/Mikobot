import ast
import asyncio
import json
import threading
from itertools import chain

from pyrogram.errors import RPCError
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Integer,
    String,
    UnicodeText,
    delete,
    inspect,
    select,
    text,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from Database.sql import (
    BASE,
    ENGINE,
    SESSION,
    ensure_columns,
    ensure_index,
    run_migration,
    unit_of_work_guard,
)
from Mikobot import OWNER_ID
from Mikobot import app as client
from Mikobot.logger import LOGGER


class Federations(BASE):
    __tablename__ = "feds"
    owner_id = Column(BigInteger)
    fed_name = Column(UnicodeText)
    fed_id = Column(UnicodeText, primary_key=True)
    fed_rules = Column(UnicodeText)
    fed_log = Column(UnicodeText)
    fed_users = Column(UnicodeText)
    fed_reason = Column(Boolean, default=False)

    def __init__(
        self,
        owner_id,
        fed_name,
        fed_id,
        fed_rules,
        fed_log,
        fed_users,
        fed_reason=False,
    ):
        self.owner_id = owner_id
        self.fed_name = fed_name
        self.fed_id = fed_id
        self.fed_rules = fed_rules
        self.fed_log = fed_log
        self.fed_users = fed_users
        self.fed_reason = fed_reason


class ChatF(BASE):
    __tablename__ = "chat_feds"
    chat_id = Column(String, primary_key=True)
    chat_name = Column(UnicodeText)
    fed_id = Column(UnicodeText, index=True)

    def __init__(self, chat_id, chat_name, fed_id):
        self.chat_id = chat_id
        self.chat_name = chat_name
        self.fed_id = fed_id


class BansF(BASE):
    __tablename__ = "bans_feds"
    fed_id = Column(UnicodeText, primary_key=True)
    user_id = Column(BigInteger, primary_key=True)
    first_name = Column(UnicodeText, nullable=False)
    last_name = Column(UnicodeText)
    user_name = Column(UnicodeText)
    reason = Column(UnicodeText, default="")
    time = Column(Integer, default=0)

    def __init__(self, fed_id, user_id, first_name, last_name, user_name, reason, time):
        self.fed_id = fed_id
        self.user_id = user_id
        # The column is NOT NULL and Telegram sends no first name for a user
        # that never set one, so the raw value could not be stored.
        self.first_name = first_name or ""
        self.last_name = last_name
        self.user_name = user_name
        self.reason = reason
        self.time = time


class FedsUserSettings(BASE):
    __tablename__ = "feds_settings"
    user_id = Column(BigInteger, primary_key=True)
    should_report = Column(Boolean, default=True)

    def __init__(self, user_id):
        self.user_id = user_id

    def __repr__(self):
        return f"<Feds report settings ({self.user_id})>"


class FedSubs(BASE):
    __tablename__ = "feds_subs"
    fed_id = Column(UnicodeText, primary_key=True)
    fed_subs = Column(UnicodeText, primary_key=True, nullable=False)

    def __init__(self, fed_id, fed_subs):
        self.fed_id = fed_id
        self.fed_subs = fed_subs

    def __repr__(self):
        return f"<Fed {self.fed_id} subscribes for {self.fed_subs}>"


# Dropping db
# Federations.__table__.drop()
# ChatF.__table__.drop()
# BansF.__table__.drop()
# FedSubs.__table__.drop()


# chat_feds filters and deletes by fed_id, which the chat_id primary key
# cannot serve without a full table scan.
ensure_index("chat_feds_fed_id_idx", "chat_feds", "fed_id")

# A federation is looked up by name and by owner, and both caches hold one
# entry per name and per owner. Two federations with the same name or the same
# owner silently overwrote each other in the cache.
ensure_index("feds_name_uc", "feds", "fed_name", unique=True)
ensure_index("feds_owner_uc", "feds", "owner_id", unique=True)

# del_fed deletes the subscriptions of a federation by subscriber, and the
# primary key starts with the federation id.
ensure_index("feds_subs_sub_idx", "feds_subs", "fed_subs")

# bans_feds filters and deletes by user_id across federations.
ensure_index("bans_feds_user_idx", "bans_feds", "user_id")


def _ensure_columns() -> None:
    """Add the reason requirement column to a federation table made earlier."""
    ensure_columns("feds", Federations)


run_migration(_ensure_columns)


def _widen_user_id_column(table: str, column: str) -> None:
    """Turn a text user id column into a BIGINT one.

    The owner of a federation and a banned user were stored as text, while
    every other user key in this package is a BIGINT. A user id above
    2**31-1 does not fit, and the column was compared with int() in three
    places.

    The column is only widened when every value in it is a number. A row that
    holds something else is left alone and reported.
    """
    if ENGINE is None:
        return
    inspector = inspect(ENGINE)
    if table not in inspector.get_table_names():
        return
    columns = {c["name"]: c for c in inspector.get_columns(table)}
    current = columns.get(column)
    if current is None:
        return
    # str() of a VARCHAR column is "VARCHAR(14)", length included, so the
    # check is on the prefix and not on the whole string.
    if (
        not str(current["type"])
        .upper()
        .startswith(("VARCHAR", "CHARACTER VARYING", "TEXT"))
    ):
        return
    with ENGINE.begin() as connection:
        odd = connection.execute(
            text(
                f'SELECT count(*) FROM "{table}" WHERE "{column}" IS NOT NULL'
                f" AND \"{column}\" !~ '^[0-9]+$'"
            )
        ).scalar()
        if odd:
            LOGGER.warning(
                "Not widening %s.%s: %d rows hold something that is not a number",
                table,
                column,
                odd,
            )
            return
        connection.execute(
            text(
                f'ALTER TABLE "{table}" ALTER COLUMN "{column}" TYPE BIGINT'
                f' USING "{column}"::bigint'
            )
        )


def _ensure_user_id_types() -> None:
    _widen_user_id_column("feds", "owner_id")
    _widen_user_id_column("bans_feds", "user_id")


run_migration(_ensure_user_id_types)

FEDS_LOCK = threading.RLock()
CHAT_FEDS_LOCK = threading.RLock()
FEDS_SETTINGS_LOCK = threading.RLock()
FEDS_SUBSCRIBER_LOCK = threading.RLock()

FEDERATION_BYNAME = {}
FEDERATION_BYOWNER = {}
FEDERATION_BYFEDID = {}

FEDERATION_CHATS = {}
FEDERATION_CHATS_BYID = {}

FEDERATION_BANNED_FULL = {}
FEDERATION_BANNED_USERID = {}

FEDERATION_NOTIFICATION = {}
FEDS_SUBSCRIBER = {}
MYFEDS_SUBSCRIBER = {}


def _parse_fusers_blob(raw, warning=None):
    """Parse a stored fusers blob into a dict, or None when unusable.

    A parse failure logs and returns None. A value that is simply not a dict
    returns None silently. Each caller keeps its own fallback value.
    """
    if not raw:
        return None
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw) if raw.startswith("{") else ast.literal_eval(raw)
    except Exception:
        try:
            data = ast.literal_eval(raw)
        except ValueError, SyntaxError, KeyError, TypeError:
            if warning:
                LOGGER.warning(warning)
            return None
    if not isinstance(data, dict):
        return None
    return data


def _fed_members(raw):
    """The member list from a federation's stored fusers blob, or []."""
    data = _parse_fusers_blob(
        raw, "Unreadable federation member list, treating it as empty"
    )
    if data is None:
        return []
    members = data.get("members", [])

    if isinstance(members, str):
        try:
            members = (
                json.loads(members)
                if members.startswith("[")
                else ast.literal_eval(members)
            )
        except Exception:
            try:
                members = ast.literal_eval(members)
            except ValueError, SyntaxError, KeyError, TypeError:
                return []

    if not isinstance(members, (list, set, tuple)):
        return []

    res = []
    for m in members:
        try:
            res.append(int(m))
        except ValueError, TypeError:
            continue
    return res


def _fed_owner(raw, default=None):
    """The owner id from a federation's stored fusers blob, or default."""
    data = _parse_fusers_blob(raw, "Unreadable federation owner field")
    if data is None:
        return default
    owner = data.get("owner", default)
    if isinstance(owner, str) and owner.startswith(("{", "[")):
        try:
            owner = ast.literal_eval(owner)
        except Exception:
            pass
    return owner


def _migrate_feds_users_to_json() -> None:
    """Migrate legacy Python stringified dicts in feds.fed_users to valid JSON."""
    if ENGINE is None:
        return
    inspector = inspect(ENGINE)
    if "feds" not in inspector.get_table_names():
        return
    with ENGINE.begin() as connection:
        rows = connection.execute(
            select(Federations.fed_id, Federations.fed_users)
        ).fetchall()
        for fid, raw_users in rows:
            if not raw_users or not isinstance(raw_users, str):
                continue
            if raw_users.startswith("{'") or "members': '" in raw_users:
                members = _fed_members(raw_users)
                owner = _fed_owner(raw_users)
                clean_json = json.dumps({"owner": str(owner or ""), "members": members})
                connection.execute(
                    text(
                        'UPDATE "feds" SET "fed_users" = :users WHERE "fed_id" = :fid'
                    ),
                    {"users": clean_json, "fid": fid},
                )


run_migration(_migrate_feds_users_to_json)


def get_fed_info(fed_id):
    get = FEDERATION_BYFEDID.get(str(fed_id))
    if get is None:
        return False
    return get


def get_fed_id(chat_id):
    get = FEDERATION_CHATS.get(str(chat_id))
    if get is None:
        return False
    else:
        return get["fid"]


@unit_of_work_guard
def get_user_fban(fed_id, user_id):
    fed_id = str(fed_id)
    try:
        uid = int(user_id)
    except ValueError, TypeError:
        return False, False, False

    user_ids = FEDERATION_BANNED_USERID.get(fed_id)
    if not user_ids or uid not in user_ids:
        return False, False, False

    cached = FEDERATION_BANNED_FULL.get(fed_id, {}).get(str(uid))
    if cached is not None:
        return cached["first_name"], cached["reason"], cached["time"]

    ban = SESSION.get(BansF, (fed_id, uid))
    if not ban:
        return None, None, None
    user_info = {
        "first_name": ban.first_name,
        "reason": ban.reason,
        "time": ban.time,
    }
    FEDERATION_BANNED_FULL.setdefault(fed_id, {})[str(uid)] = user_info
    return user_info["first_name"], user_info["reason"], user_info["time"]


def get_user_owner_fed_full(user_id):
    user_feds = []
    try:
        uid = int(user_id)
    except ValueError, TypeError:
        return user_feds
    for f in FEDERATION_BYFEDID:
        owner = _fed_owner(FEDERATION_BYFEDID[f].get("fusers"))
        if owner is not None and uid == int(owner):
            user_feds.append({"fed_id": f, "fed": FEDERATION_BYFEDID[f]})
    return user_feds


@unit_of_work_guard
def get_user_fbanlist(user_id):
    try:
        uid = int(user_id)
    except ValueError, TypeError:
        return "", []

    bans = SESSION.scalars(select(BansF).where(BansF.user_id == uid)).all()
    user_name = ""
    fedname = []
    for ban in bans:
        if not user_name and ban.first_name:
            user_name = ban.first_name
        fedname.append([ban.fed_id, ban.reason])
    return user_name, fedname


@unit_of_work_guard
def new_fed(owner_id, fed_name, fed_id):
    with FEDS_LOCK:
        global FEDERATION_BYOWNER, FEDERATION_BYFEDID, FEDERATION_BYNAME
        fed_users = json.dumps({"owner": str(owner_id), "members": []})
        fed = Federations(
            int(owner_id),
            fed_name,
            str(fed_id),
            "Rules is not set in this federation.",
            None,
            fed_users,
            False,
        )
        SESSION.add(fed)
        SESSION.commit()
        FEDERATION_BYOWNER[str(owner_id)] = {
            "fid": str(fed_id),
            "fname": fed_name,
            "frules": "Rules is not set in this federation.",
            "flog": None,
            "fusers": fed_users,
            "members_set": set(),
            "fed_reason": False,
        }
        FEDERATION_BYFEDID[str(fed_id)] = {
            "owner": str(owner_id),
            "fname": fed_name,
            "frules": "Rules is not set in this federation.",
            "flog": None,
            "fusers": fed_users,
            "members_set": set(),
            "fed_reason": False,
        }
        FEDERATION_BYNAME[fed_name] = {
            "fid": str(fed_id),
            "owner": str(owner_id),
            "frules": "Rules is not set in this federation.",
            "flog": None,
            "fusers": fed_users,
            "members_set": set(),
            "fed_reason": False,
        }
        return fed


def del_fed(fed_id, user_id):
    with FEDS_LOCK:
        global \
            FEDERATION_BYOWNER, \
            FEDERATION_BYFEDID, \
            FEDERATION_BYNAME, \
            FEDERATION_CHATS, \
            FEDERATION_CHATS_BYID, \
            FEDERATION_BANNED_USERID, \
            FEDERATION_BANNED_FULL
        fed_id = str(fed_id)
        session = Session(ENGINE)
        try:
            curr = session.get(Federations, fed_id)
            if not curr:
                return False
            if int(curr.owner_id) != int(user_id) and int(user_id) != int(OWNER_ID):
                return False

            owner_id = str(curr.owner_id)
            fed_name = curr.fed_name
            chat_ids = [
                str(chat_id)
                for chat_id in session.execute(
                    select(ChatF.chat_id).where(ChatF.fed_id == fed_id)
                ).scalars()
            ]

            session.execute(delete(ChatF).where(ChatF.fed_id == fed_id))
            session.execute(delete(BansF).where(BansF.fed_id == fed_id))
            session.execute(
                delete(FedSubs).where(
                    (FedSubs.fed_id == fed_id) | (FedSubs.fed_subs == fed_id)
                )
            )
            session.delete(curr)
            session.commit()
        except SQLAlchemyError:
            session.rollback()
            LOGGER.exception("Unable to delete federation %s", fed_id)
            return False
        finally:
            session.close()

        FEDERATION_BYOWNER.pop(owner_id, None)
        FEDERATION_BYFEDID.pop(fed_id, None)
        cached_fed = FEDERATION_BYNAME.get(fed_name)
        if cached_fed and str(cached_fed.get("fid")) == fed_id:
            FEDERATION_BYNAME.pop(fed_name, None)
        for chat_id in chat_ids:
            FEDERATION_CHATS.pop(str(chat_id), None)
        FEDERATION_CHATS_BYID.pop(fed_id, None)
        FEDERATION_BANNED_USERID.pop(fed_id, None)
        FEDERATION_BANNED_FULL.pop(fed_id, None)
        FEDS_SUBSCRIBER.pop(fed_id, None)
        for subscribers in FEDS_SUBSCRIBER.values():
            subscribers.discard(fed_id)
        MYFEDS_SUBSCRIBER.pop(fed_id, None)
        for subscriptions in MYFEDS_SUBSCRIBER.values():
            subscriptions.discard(fed_id)
        return True


@unit_of_work_guard
def rename_fed(fed_id, owner_id, newname):
    with FEDS_LOCK:
        global FEDERATION_BYFEDID, FEDERATION_BYOWNER, FEDERATION_BYNAME
        fed = SESSION.get(Federations, fed_id)
        if not fed:
            return False
        fed.fed_name = newname
        SESSION.commit()

        oldname = FEDERATION_BYFEDID[str(fed_id)]["fname"]
        tempdata = FEDERATION_BYNAME[oldname]
        FEDERATION_BYNAME.pop(oldname)

        FEDERATION_BYOWNER[str(owner_id)]["fname"] = newname
        FEDERATION_BYFEDID[str(fed_id)]["fname"] = newname
        FEDERATION_BYNAME[newname] = tempdata
        return True


@unit_of_work_guard
def chat_join_fed(fed_id, chat_name, chat_id):
    with FEDS_LOCK:
        global FEDERATION_CHATS, FEDERATION_CHATS_BYID
        r = ChatF(str(chat_id), chat_name, str(fed_id))
        SESSION.add(r)
        SESSION.commit()
        FEDERATION_CHATS[str(chat_id)] = {
            "chat_name": chat_name,
            "fid": str(fed_id),
        }
        chats = FEDERATION_CHATS_BYID.setdefault(str(fed_id), [])
        if str(chat_id) not in chats:
            chats.append(str(chat_id))
        return r


@unit_of_work_guard
def migrate_chat(old_chat_id, new_chat_id):
    with CHAT_FEDS_LOCK:
        global FEDERATION_CHATS, FEDERATION_CHATS_BYID
        row = SESSION.get(ChatF, str(old_chat_id))
        if row:
            row.chat_id = str(new_chat_id)
        SESSION.commit()

        entry = FEDERATION_CHATS.pop(str(old_chat_id), None)
        if entry is not None:
            FEDERATION_CHATS[str(new_chat_id)] = entry
            for chats in FEDERATION_CHATS_BYID.values():
                if str(old_chat_id) in chats:
                    chats[chats.index(str(old_chat_id))] = str(new_chat_id)


def search_user_in_fed(fed_id, user_id):
    getfed = FEDERATION_BYFEDID.get(str(fed_id))
    if getfed is None:
        return False
    members = getfed.get("members_set")
    if members is None:
        members = set(_fed_members(getfed.get("fusers")))
        getfed["members_set"] = members
    try:
        return int(user_id) in members
    except ValueError, TypeError:
        return False


@unit_of_work_guard
def user_demote_fed(fed_id, user_id):
    with FEDS_LOCK:
        global FEDERATION_BYOWNER, FEDERATION_BYFEDID, FEDERATION_BYNAME
        getfed = FEDERATION_BYFEDID.get(str(fed_id))
        if getfed is None:
            return False
        owner_id = getfed["owner"]
        fed_name = getfed["fname"]
        fed_rules = getfed["frules"]
        fed_log = getfed["flog"]
        members = _fed_members(getfed["fusers"])
        # remove() raises ValueError when the id is not there, which the caller
        # only reaches after a stale read, and that used to surface as a crash
        # rather than a failed demotion.
        try:
            uid = int(user_id)
        except ValueError, TypeError:
            return False
        if uid not in members:
            return False
        members = [member for member in members if int(member) != uid]
        fed_users = json.dumps({"owner": str(owner_id), "members": members})
        fed = Federations(
            int(owner_id),
            fed_name,
            str(fed_id),
            fed_rules,
            fed_log,
            fed_users,
            getfed.get("fed_reason", False),
        )
        SESSION.merge(fed)
        SESSION.commit()
        members_set = set(members)
        for d in (
            FEDERATION_BYOWNER.get(str(owner_id)),
            FEDERATION_BYFEDID.get(str(fed_id)),
            FEDERATION_BYNAME.get(fed_name),
        ):
            if d is not None:
                d["fusers"] = fed_users
                d["members_set"] = members_set
        return True


@unit_of_work_guard
def user_join_fed(fed_id, user_id):
    with FEDS_LOCK:
        global FEDERATION_BYOWNER, FEDERATION_BYFEDID, FEDERATION_BYNAME
        getfed = FEDERATION_BYFEDID.get(str(fed_id))
        if getfed is None:
            return False
        owner_id = getfed["owner"]
        fed_name = getfed["fname"]
        fed_rules = getfed["frules"]
        fed_log = getfed["flog"]
        members = _fed_members(getfed["fusers"])
        try:
            uid = int(user_id)
        except ValueError, TypeError:
            return False
        if uid not in members:
            members.append(uid)
        fed_users = json.dumps({"owner": str(owner_id), "members": members})
        fed = Federations(
            int(owner_id),
            fed_name,
            str(fed_id),
            fed_rules,
            fed_log,
            fed_users,
            getfed.get("fed_reason", False),
        )
        SESSION.merge(fed)
        SESSION.commit()
        members_set = set(members)
        for d in (
            FEDERATION_BYOWNER.get(str(owner_id)),
            FEDERATION_BYFEDID.get(str(fed_id)),
            FEDERATION_BYNAME.get(fed_name),
        ):
            if d is not None:
                d["fusers"] = fed_users
                d["members_set"] = members_set
        return True


@unit_of_work_guard
def chat_leave_fed(chat_id):
    with FEDS_LOCK:
        global FEDERATION_CHATS, FEDERATION_CHATS_BYID
        fed_info = FEDERATION_CHATS.get(str(chat_id))
        if fed_info is None:
            return False
        fed_id = fed_info["fid"]
        curr = SESSION.get(ChatF, str(chat_id))
        if curr:
            SESSION.delete(curr)
            SESSION.commit()
        FEDERATION_CHATS.pop(str(chat_id), None)
        chats = FEDERATION_CHATS_BYID.get(str(fed_id))
        if chats:
            if str(chat_id) in chats:
                chats.remove(str(chat_id))
            if not chats:
                FEDERATION_CHATS_BYID.pop(str(fed_id), None)
        return True


def all_fed_chats(fed_id):
    with FEDS_LOCK:
        getfed = FEDERATION_CHATS_BYID.get(fed_id)
        if getfed is None:
            return []
        else:
            return getfed


def all_fed_users(fed_id):
    with FEDS_LOCK:
        getfed = FEDERATION_BYFEDID.get(str(fed_id))
        if getfed is None:
            return False
        fed_admins = _fed_members(getfed["fusers"])
        fed_owner = _fed_owner(getfed["fusers"])
        if fed_owner is not None:
            fed_admins.append(int(fed_owner))
        return fed_admins


def all_fed_members(fed_id):
    with FEDS_LOCK:
        getfed = FEDERATION_BYFEDID.get(str(fed_id))
        if getfed is None:
            return False
        return _fed_members(getfed["fusers"])


@unit_of_work_guard
def set_frules(fed_id, rules):
    with FEDS_LOCK:
        global FEDERATION_BYOWNER, FEDERATION_BYFEDID, FEDERATION_BYNAME
        getfed = FEDERATION_BYFEDID.get(str(fed_id))
        owner_id = getfed["owner"]
        fed_name = getfed["fname"]
        fed_members = getfed["fusers"]
        fed_rules = str(rules)
        fed_log = getfed["flog"]
        fed = Federations(
            int(owner_id),
            fed_name,
            str(fed_id),
            fed_rules,
            fed_log,
            str(fed_members),
            getfed.get("fed_reason", False),
        )
        SESSION.merge(fed)
        SESSION.commit()
        FEDERATION_BYOWNER[str(owner_id)]["frules"] = fed_rules
        FEDERATION_BYFEDID[str(fed_id)]["frules"] = fed_rules
        FEDERATION_BYNAME[fed_name]["frules"] = fed_rules
        return True


def get_frules(fed_id):
    with FEDS_LOCK:
        rules = FEDERATION_BYFEDID[str(fed_id)]["frules"]
        return rules


@unit_of_work_guard
def fban_user(fed_id, user_id, first_name, last_name, user_name, reason, time):
    with FEDS_LOCK:
        try:
            ban = SESSION.get(BansF, (str(fed_id), int(user_id)))
            if ban is None:
                ban = BansF(
                    str(fed_id),
                    int(user_id),
                    first_name,
                    last_name,
                    user_name,
                    reason,
                    time,
                )
                SESSION.add(ban)
            else:
                ban.first_name = first_name
                ban.last_name = last_name
                ban.user_name = user_name
                ban.reason = reason
                ban.time = time
            SESSION.commit()
        except SQLAlchemyError:
            SESSION.rollback()
            LOGGER.exception(
                "Unable to persist federation ban for fed %s user %s", fed_id, user_id
            )
            return False
        user_ids = FEDERATION_BANNED_USERID.setdefault(str(fed_id), set())
        if isinstance(user_ids, set):
            user_ids.add(int(user_id))
        elif int(user_id) not in user_ids:
            user_ids.append(int(user_id))
        FEDERATION_BANNED_FULL.setdefault(str(fed_id), {})[str(user_id)] = {
            "first_name": first_name,
            "reason": reason,
            "time": time,
        }
        return ban


@unit_of_work_guard
def multi_fban_user(
    multi_fed_id,
    multi_user_id,
    multi_first_name,
    multi_last_name,
    multi_user_name,
    multi_reason,
):
    with FEDS_LOCK:
        try:
            counter = 0
            for fed_id, user_id, first_name, last_name, user_name, reason in zip(
                multi_fed_id,
                multi_user_id,
                multi_first_name,
                multi_last_name,
                multi_user_name,
                multi_reason,
                strict=True,
            ):
                ban = SESSION.get(BansF, (str(fed_id), int(user_id)))
                if ban is None:
                    ban = BansF(
                        str(fed_id),
                        int(user_id),
                        first_name,
                        last_name,
                        user_name,
                        reason,
                        0,
                    )
                    SESSION.add(ban)
                else:
                    ban.first_name = first_name
                    ban.last_name = last_name
                    ban.user_name = user_name
                    ban.reason = reason
                    ban.time = 0
                counter += 1
            SESSION.commit()
            for fed_id, user_id, first_name, reason in zip(
                multi_fed_id,
                multi_user_id,
                multi_first_name,
                multi_reason,
                strict=True,
            ):
                fed_id = str(fed_id)
                user_id = str(user_id)
                user_ids = FEDERATION_BANNED_USERID.setdefault(fed_id, set())
                if isinstance(user_ids, set):
                    user_ids.add(int(user_id))
                elif int(user_id) not in user_ids:
                    user_ids.append(int(user_id))
                FEDERATION_BANNED_FULL.setdefault(fed_id, {})[user_id] = {
                    "first_name": first_name,
                    "reason": reason,
                    "time": 0,
                }
        except SQLAlchemyError:
            SESSION.rollback()
            LOGGER.exception("Unable to persist %d federation bans", len(multi_fed_id))
            return False
        return counter


@unit_of_work_guard
def un_fban_user(fed_id, user_id):
    with FEDS_LOCK:
        try:
            ban = SESSION.get(BansF, (str(fed_id), int(user_id)))
            if ban is None:
                return None
            SESSION.delete(ban)
            SESSION.commit()
        except SQLAlchemyError:
            SESSION.rollback()
            LOGGER.exception(
                "Unable to remove federation ban for fed %s user %s", fed_id, user_id
            )
            return False
        user_ids = FEDERATION_BANNED_USERID.get(str(fed_id))
        if isinstance(user_ids, set):
            user_ids.discard(int(user_id))
        elif isinstance(user_ids, list) and int(user_id) in user_ids:
            user_ids.remove(int(user_id))
        if not user_ids:
            FEDERATION_BANNED_USERID.pop(str(fed_id), None)
        full_bans = FEDERATION_BANNED_FULL.get(str(fed_id), {})
        full_bans.pop(str(user_id), None)
        if not full_bans:
            FEDERATION_BANNED_FULL.pop(str(fed_id), None)
        return ban


@unit_of_work_guard
def get_fban_user(fed_id, user_id):
    fed_id = str(fed_id)
    user_id = str(user_id)
    user_ids = FEDERATION_BANNED_USERID.get(fed_id)
    if not user_ids or int(user_id) not in user_ids:
        return False, None, None

    try:
        ban = SESSION.get(BansF, (fed_id, int(user_id)))
        if ban is None:
            return False, None, None
        return True, ban.reason, ban.time
    finally:
        SESSION.close()


def get_all_fban_users(fed_id):
    list_fbanned = FEDERATION_BANNED_USERID.get(str(fed_id))
    if list_fbanned is None:
        FEDERATION_BANNED_USERID[str(fed_id)] = set()
        return []
    return list(list_fbanned)


@unit_of_work_guard
def get_all_fban_users_target(fed_id, user_id):
    fed_id = str(fed_id)
    user_id = str(user_id)
    cached = FEDERATION_BANNED_FULL.get(fed_id, {}).get(user_id)
    if cached is not None:
        return cached
    try:
        ban = SESSION.get(BansF, (fed_id, int(user_id)))
        if ban is None:
            return False
        return {
            "first_name": ban.first_name,
            "last_name": ban.last_name,
            "user_name": ban.user_name,
            "reason": ban.reason,
            "date": ban.time,
            "time": ban.time,
        }
    finally:
        SESSION.close()


def get_all_fban_users_global():
    return list(chain.from_iterable(FEDERATION_BANNED_USERID.values()))


def get_all_feds_users_global():
    return list(FEDERATION_BYFEDID.values())


def search_fed_by_id(fed_id):
    return FEDERATION_BYFEDID.get(fed_id) or False


def get_fed_reason(fed_id):
    getfed = FEDERATION_BYFEDID.get(str(fed_id))
    return bool(getfed.get("fed_reason")) if getfed else False


@unit_of_work_guard
def set_fed_reason(fed_id, enabled):
    with FEDS_LOCK:
        fed = SESSION.get(Federations, str(fed_id))
        if fed is None:
            return False
        fed.fed_reason = bool(enabled)
        SESSION.commit()

        enable = bool(enabled)
        getfed = FEDERATION_BYFEDID.get(str(fed_id))
        if getfed is not None:
            getfed["fed_reason"] = enable
        for cache in (FEDERATION_BYOWNER, FEDERATION_BYNAME):
            for entry in cache.values():
                if str(entry.get("fid")) == str(fed_id):
                    entry["fed_reason"] = enable
        return True


def user_feds_report(user_id: int) -> bool:
    user_setting = FEDERATION_NOTIFICATION.get(str(user_id))
    if user_setting is None:
        user_setting = True
    return user_setting


@unit_of_work_guard
def set_feds_setting(user_id: int, setting: bool):
    with FEDS_SETTINGS_LOCK:
        global FEDERATION_NOTIFICATION
        user_setting = SESSION.get(FedsUserSettings, user_id)
        if not user_setting:
            user_setting = FedsUserSettings(user_id)

        user_setting.should_report = setting
        SESSION.add(user_setting)
        SESSION.commit()
        FEDERATION_NOTIFICATION[str(user_id)] = setting


async def get_fed_log(fed_id):
    if (fed_setting := FEDERATION_BYFEDID.get(str(fed_id))) is None:
        fed_setting = False
        return fed_setting
    if fed_setting.get("flog") is None:
        return False
    elif fed_setting.get("flog"):
        try:
            await client.get_chat(fed_setting.get("flog"))
        except RPCError:
            # Chat gone or the bot lost access: drop the stored log channel.
            await asyncio.to_thread(set_fed_log, fed_id, None)
            return False
        return fed_setting.get("flog")
    else:
        return False


@unit_of_work_guard
def set_fed_log(fed_id, chat_id):
    with FEDS_LOCK:
        global FEDERATION_BYOWNER, FEDERATION_BYFEDID, FEDERATION_BYNAME
        getfed = FEDERATION_BYFEDID.get(str(fed_id))
        owner_id = getfed["owner"]
        fed_name = getfed["fname"]
        fed_members = getfed["fusers"]
        fed_rules = getfed["frules"]
        fed_log = None if chat_id is None else str(chat_id)
        fed = Federations(
            int(owner_id),
            fed_name,
            str(fed_id),
            fed_rules,
            fed_log,
            str(fed_members),
            getfed.get("fed_reason", False),
        )
        SESSION.merge(fed)
        SESSION.commit()
        FEDERATION_BYOWNER[str(owner_id)]["flog"] = fed_log
        FEDERATION_BYFEDID[str(fed_id)]["flog"] = fed_log
        FEDERATION_BYNAME[fed_name]["flog"] = fed_log
        return True


@unit_of_work_guard
def subs_fed(fed_id, my_fed):
    fed_id, my_fed = str(fed_id), str(my_fed)
    with FEDS_SUBSCRIBER_LOCK:
        if get_spec_subs(fed_id, my_fed):
            return False
        SESSION.merge(FedSubs(fed_id, my_fed))
        SESSION.commit()
        FEDS_SUBSCRIBER.setdefault(fed_id, set()).add(my_fed)
        MYFEDS_SUBSCRIBER.setdefault(my_fed, set()).add(fed_id)
        return True


@unit_of_work_guard
def unsubs_fed(fed_id, my_fed):
    fed_id, my_fed = str(fed_id), str(my_fed)
    with FEDS_SUBSCRIBER_LOCK:
        getsubs = SESSION.get(FedSubs, (fed_id, my_fed))
        if getsubs is None:
            SESSION.close()
            return False
        SESSION.delete(getsubs)
        SESSION.commit()
        subscribers = FEDS_SUBSCRIBER.get(fed_id)
        if subscribers:
            subscribers.discard(my_fed)
            if not subscribers:
                FEDS_SUBSCRIBER.pop(fed_id, None)
        sources = MYFEDS_SUBSCRIBER.get(my_fed)
        if sources:
            sources.discard(fed_id)
            if not sources:
                MYFEDS_SUBSCRIBER.pop(my_fed, None)
        return True


def get_spec_subs(fed_id, fed_target):
    return str(fed_target) in FEDS_SUBSCRIBER.get(str(fed_id), set())


def get_mysubs(my_fed):
    return list(MYFEDS_SUBSCRIBER.get(str(my_fed), set()))


def get_subscriber(fed_id):
    return set(FEDS_SUBSCRIBER.get(str(fed_id), set()))


def __load_all_feds():
    global FEDERATION_BYOWNER, FEDERATION_BYFEDID, FEDERATION_BYNAME
    if SESSION is None:
        return
    try:
        feds = SESSION.scalars(select(Federations)).all()
        for x in feds:
            members_set = set(_fed_members(x.fed_users))
            # Fed by Owner. The cache is keyed by the owner as a string, so
            # the owner id read out of the row has to be turned into one.
            FEDERATION_BYOWNER[str(x.owner_id)] = {
                "fid": str(x.fed_id),
                "fname": x.fed_name,
                "frules": x.fed_rules,
                "flog": x.fed_log,
                "fusers": str(x.fed_users),
                "members_set": members_set,
                "fed_reason": bool(x.fed_reason),
            }
            FEDERATION_BYFEDID[str(x.fed_id)] = {
                "owner": str(x.owner_id),
                "fname": x.fed_name,
                "frules": x.fed_rules,
                "flog": x.fed_log,
                "fusers": str(x.fed_users),
                "members_set": members_set,
                "fed_reason": bool(x.fed_reason),
            }
            FEDERATION_BYNAME[x.fed_name] = {
                "fid": str(x.fed_id),
                "owner": str(x.owner_id),
                "frules": x.fed_rules,
                "flog": x.fed_log,
                "fusers": str(x.fed_users),
                "members_set": members_set,
                "fed_reason": bool(x.fed_reason),
            }
    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load feds_sql data")
    finally:
        SESSION.close()


def __load_all_feds_chats():
    global FEDERATION_CHATS, FEDERATION_CHATS_BYID
    if SESSION is None:
        return
    try:
        qall = SESSION.scalars(select(ChatF)).all()
        FEDERATION_CHATS = {}
        FEDERATION_CHATS_BYID = {}
        for x in qall:
            FEDERATION_CHATS[x.chat_id] = {"chat_name": x.chat_name, "fid": x.fed_id}
            FEDERATION_CHATS_BYID.setdefault(x.fed_id, []).append(x.chat_id)
    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load feds_sql data")
    finally:
        SESSION.close()


def __load_all_feds_banned():
    global FEDERATION_BANNED_USERID, FEDERATION_BANNED_FULL
    if SESSION is None:
        return
    try:
        FEDERATION_BANNED_USERID = {}
        FEDERATION_BANNED_FULL = {}
        rows = SESSION.execute(select(BansF.fed_id, BansF.user_id)).all()
        for fed_id, user_id in rows:
            user_ids = FEDERATION_BANNED_USERID.setdefault(str(fed_id), set())
            user_ids.add(int(user_id))
    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load feds_sql data")
    finally:
        SESSION.close()


def __load_all_feds_settings():
    global FEDERATION_NOTIFICATION
    if SESSION is None:
        return
    try:
        getuser = SESSION.scalars(select(FedsUserSettings)).all()
        for x in getuser:
            FEDERATION_NOTIFICATION[str(x.user_id)] = x.should_report
    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load feds_sql data")
    finally:
        SESSION.close()


def __load_feds_subscriber():
    global FEDS_SUBSCRIBER
    global MYFEDS_SUBSCRIBER
    if SESSION is None:
        return
    try:
        FEDS_SUBSCRIBER = {}
        MYFEDS_SUBSCRIBER = {}
        for subscription in SESSION.scalars(select(FedSubs)).all():
            FEDS_SUBSCRIBER.setdefault(subscription.fed_id, set()).add(
                subscription.fed_subs
            )
            MYFEDS_SUBSCRIBER.setdefault(subscription.fed_subs, set()).add(
                subscription.fed_id
            )
    except Exception:
        from Mikobot.logger import LOGGER

        LOGGER.exception("Failed to load feds_sql data")
    finally:
        SESSION.close()
