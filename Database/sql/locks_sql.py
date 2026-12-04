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

import json
import threading
from dataclasses import dataclass

from sqlalchemy import Boolean, Column, String, UnicodeText, select

from Database.sql import (
    BASE,
    SESSION,
    ensure_columns,
    run_migration,
    unit_of_work_guard,
)


class Permissions(BASE):
    __tablename__ = "permissions"
    chat_id = Column(String, primary_key=True)
    # Booleans mean "is this locked", NOT "is this allowed"
    audio = Column(Boolean, default=False)
    voice = Column(Boolean, default=False)
    contact = Column(Boolean, default=False)
    video = Column(Boolean, default=False)
    document = Column(Boolean, default=False)
    photo = Column(Boolean, default=False)
    sticker = Column(Boolean, default=False)
    gif = Column(Boolean, default=False)
    url = Column(Boolean, default=False)
    bots = Column(Boolean, default=False)
    forward = Column(Boolean, default=False)
    game = Column(Boolean, default=False)
    location = Column(Boolean, default=False)
    rtl = Column(Boolean, default=False)
    button = Column(Boolean, default=False)
    egame = Column(Boolean, default=False)
    inline = Column(Boolean, default=False)
    videonote = Column(Boolean, default=False)
    stickerpremium = Column(Boolean, default=False)
    stickeranimated = Column(Boolean, default=False)
    cashtag = Column(Boolean, default=False)
    checklist = Column(Boolean, default=False)
    comment = Column(Boolean, default=False)
    cjk = Column(Boolean, default=False)
    cyrillic = Column(Boolean, default=False)
    emojionly = Column(Boolean, default=False)
    externalreply = Column(Boolean, default=False)
    forwardstory = Column(Boolean, default=False)
    guestbot = Column(Boolean, default=False)
    zalgo = Column(Boolean, default=False)
    botlink = Column(Boolean, default=False)
    # JSON map of locktype to the reason (and inline action) set with /lock.
    lock_actions = Column(UnicodeText, default="")

    def __init__(self, chat_id):
        self.chat_id = str(chat_id)
        self.audio = False
        self.voice = False
        self.contact = False
        self.video = False
        self.document = False
        self.photo = False
        self.sticker = False
        self.gif = False
        self.url = False
        self.bots = False
        self.forward = False
        self.game = False
        self.location = False
        self.rtl = False
        self.button = False
        self.egame = False
        self.inline = False
        self.videonote = False
        self.stickerpremium = False
        self.stickeranimated = False
        self.cashtag = False
        self.checklist = False
        self.comment = False
        self.cjk = False
        self.cyrillic = False
        self.emojionly = False
        self.externalreply = False
        self.forwardstory = False
        self.guestbot = False
        self.zalgo = False
        self.botlink = False
        self.lock_actions = ""

    def __repr__(self):
        return f"<ᴘᴇʀᴍɪssɪᴏɴs ғᴏʀ {self.chat_id}>"


class AllowedItem(BASE):
    __tablename__ = "allowed_items"
    chat_id = Column(String, primary_key=True)
    # Which locktype this exemption applies to, e.g. "url" or "forward".
    lockable = Column(String(32), primary_key=True)
    # Domain, bot id, invite link or pack name. Stored lowercase so lookups
    # do not have to normalise on every message.
    item = Column(String(256), primary_key=True)

    def __init__(self, chat_id, lockable, item):
        self.chat_id = str(chat_id)
        self.lockable = lockable
        self.item = str(item).lower()

    def __repr__(self):
        return f"<ᴀʟʟᴏᴡᴇᴅ {self.lockable} {self.item} ғᴏʀ {self.chat_id}>"


class Restrictions(BASE):
    __tablename__ = "restrictions"
    chat_id = Column(String, primary_key=True)
    # Booleans mean "is this restricted", NOT "is this allowed"
    messages = Column(Boolean, default=False)
    media = Column(Boolean, default=False)
    other = Column(Boolean, default=False)
    preview = Column(Boolean, default=False)

    def __init__(self, chat_id):
        self.chat_id = str(chat_id)
        self.messages = False
        self.media = False
        self.other = False
        self.preview = False

    def __repr__(self):
        return f"<ʀᴇsᴛʀɪᴄᴛɪᴏɴs ғᴏʀ {self.chat_id}>"


# Corrupt schema: uncomment the drop below, run the bot once, then re-comment it.

# Permissions.__table__.drop()

PERM_LOCK = threading.RLock()
RESTR_LOCK = threading.RLock()

LOCK_COLUMNS = [
    column.name for column in Permissions.__table__.columns if column.name != "chat_id"
]


def _ensure_columns() -> None:
    """Add locktype columns introduced after the table was first created."""
    ensure_columns("permissions", Permissions)


run_migration(_ensure_columns)


@dataclass
class ChatLocks:
    """A detached copy of one chat's lock row.

    The columns are copied out rather than kept as the ORM row because a
    committed row is expired, and reading it afterwards tries to lazy-load from
    the session the helper has already closed.
    """

    chat_id: str
    audio: bool = False
    voice: bool = False
    contact: bool = False
    video: bool = False
    document: bool = False
    photo: bool = False
    sticker: bool = False
    gif: bool = False
    url: bool = False
    bots: bool = False
    forward: bool = False
    game: bool = False
    location: bool = False
    rtl: bool = False
    button: bool = False
    egame: bool = False
    inline: bool = False
    videonote: bool = False
    stickerpremium: bool = False
    stickeranimated: bool = False
    cashtag: bool = False
    checklist: bool = False
    comment: bool = False
    cjk: bool = False
    cyrillic: bool = False
    emojionly: bool = False
    externalreply: bool = False
    forwardstory: bool = False
    guestbot: bool = False
    zalgo: bool = False
    botlink: bool = False
    lock_actions: str = ""

    @classmethod
    def from_row(cls, row, chat_id=None):
        values = {
            name: (
                str(getattr(row, name) or "")
                if name == "lock_actions"
                else bool(getattr(row, name))
            )
            for name in LOCK_COLUMNS
        }
        return cls(
            chat_id=str(chat_id if chat_id is not None else row.chat_id), **values
        )


# Chat locks are read on every message by del_lockables, and a chat with no row
# is the common case, so an absent chat is cached as None rather than left to be
# looked up again for every message.
PERM_CACHE: dict[str, ChatLocks | None] = {}
# Allowlist items are read for every message that trips a lock. They change
# rarely, so they are cached like the locks and invalidated on every write.
ALLOW_CACHE: dict[tuple[str, str], frozenset[str]] = {}


def cached_locks(chat_id):
    """The preloaded lock state, with no unit of work and no query."""
    return PERM_CACHE.get(str(chat_id))


def _cache_permissions(chat_id, locks):
    with PERM_LOCK:
        PERM_CACHE[str(chat_id)] = locks
    return locks


@unit_of_work_guard
def init_permissions(chat_id, reset=False):
    curr_perm = SESSION.get(Permissions, str(chat_id))
    if curr_perm and not reset:
        return _cache_permissions(chat_id, ChatLocks.from_row(curr_perm))
    if reset and curr_perm:
        SESSION.delete(curr_perm)
        SESSION.flush()
    perm = Permissions(str(chat_id))
    SESSION.add(perm)
    SESSION.flush()
    locks = ChatLocks.from_row(perm)
    SESSION.commit()
    return _cache_permissions(chat_id, locks)


@unit_of_work_guard
def init_restrictions(chat_id, reset=False):
    curr_restr = SESSION.get(Restrictions, str(chat_id))
    if curr_restr and not reset:
        return curr_restr
    if reset and curr_restr:
        SESSION.delete(curr_restr)
        SESSION.flush()
    restr = Restrictions(str(chat_id))
    SESSION.add(restr)
    SESSION.commit()
    return restr


@unit_of_work_guard
def update_lock(chat_id, lock_type, locked):
    with PERM_LOCK:
        curr_perm = SESSION.get(Permissions, str(chat_id))
        if not curr_perm:
            # init_permissions returns a snapshot for the cache, so the row to
            # write is built here and cached from the end of this function.
            curr_perm = Permissions(str(chat_id))

        if lock_type in LOCK_COLUMNS:
            setattr(curr_perm, lock_type, locked)

        SESSION.add(curr_perm)
        SESSION.flush()
        locks = ChatLocks.from_row(curr_perm)
        SESSION.commit()
        _cache_permissions(chat_id, locks)


@unit_of_work_guard
def update_restriction(chat_id, restr_type, locked):
    with RESTR_LOCK:
        curr_restr = SESSION.get(Restrictions, str(chat_id))
        if not curr_restr:
            curr_restr = init_restrictions(chat_id)

        if restr_type == "messages":
            curr_restr.messages = locked
        elif restr_type == "media":
            curr_restr.media = locked
        elif restr_type == "other":
            curr_restr.other = locked
        elif restr_type == "previews":
            curr_restr.preview = locked
        elif restr_type == "all":
            curr_restr.messages = locked
            curr_restr.media = locked
            curr_restr.other = locked
            curr_restr.preview = locked
        SESSION.add(curr_restr)
        SESSION.commit()


@unit_of_work_guard
def get_locks(chat_id):
    """The chat's lock state, from memory, or None when it has none."""
    key = str(chat_id)
    if key in PERM_CACHE:
        return PERM_CACHE[key]
    try:
        with PERM_LOCK:
            if key not in PERM_CACHE:
                row = SESSION.get(Permissions, key)
                PERM_CACHE[key] = ChatLocks.from_row(row) if row else None
            return PERM_CACHE[key]
    finally:
        SESSION.close()


@unit_of_work_guard
def get_restr(chat_id):
    try:
        return SESSION.get(Restrictions, str(chat_id))
    finally:
        SESSION.close()


@unit_of_work_guard
def migrate_chat(old_chat_id, new_chat_id):
    with PERM_LOCK:
        perms = SESSION.get(Permissions, str(old_chat_id))
        locks = None
        if perms:
            perms.chat_id = str(new_chat_id)
            locks = ChatLocks.from_row(perms, chat_id=new_chat_id)
        SESSION.commit()
        PERM_CACHE.pop(str(old_chat_id), None)
        PERM_CACHE[str(new_chat_id)] = locks

    with RESTR_LOCK:
        rest = SESSION.get(Restrictions, str(old_chat_id))
        if rest:
            rest.chat_id = str(new_chat_id)
        SESSION.commit()


def __load_locks_cache():
    """Read every chat's locks once, so the message path never queries."""
    if SESSION is None:
        return
    try:
        rows = SESSION.scalars(select(Permissions)).all()
        with PERM_LOCK:
            PERM_CACHE.clear()
            for row in rows:
                PERM_CACHE[row.chat_id] = ChatLocks.from_row(row)
        allowed = SESSION.scalars(select(AllowedItem)).all()
        with PERM_LOCK:
            ALLOW_CACHE.clear()
            for row in allowed:
                ALLOW_CACHE.setdefault((row.chat_id, row.lockable), set()).add(row.item)
            for key, items in list(ALLOW_CACHE.items()):
                ALLOW_CACHE[key] = frozenset(items)
    except Exception:
        pass
    finally:
        SESSION.close()


@unit_of_work_guard
def allow_item(chat_id, lockable, item):
    """Add an exemption for one locktype. Repeatable and case-insensitive."""
    with PERM_LOCK:
        SESSION.merge(AllowedItem(str(chat_id), lockable, str(item).lower()))
        SESSION.commit()
    ALLOW_CACHE.pop((str(chat_id), lockable), None)


@unit_of_work_guard
def unallow_item(chat_id, lockable, item):
    with PERM_LOCK:
        row = SESSION.get(AllowedItem, (str(chat_id), lockable, str(item).lower()))
        if row:
            SESSION.delete(row)
            SESSION.commit()
    ALLOW_CACHE.pop((str(chat_id), lockable), None)


@unit_of_work_guard
def rmallow_all(chat_id):
    with PERM_LOCK:
        for row in SESSION.scalars(
            select(AllowedItem).where(AllowedItem.chat_id == str(chat_id))
        ).all():
            SESSION.delete(row)
        SESSION.commit()
    for key in [key for key in ALLOW_CACHE if key[0] == str(chat_id)]:
        ALLOW_CACHE.pop(key, None)


@unit_of_work_guard
def list_allowed(chat_id):
    """Every exemption for a chat, as (lockable, item) pairs."""
    try:
        return [
            (row.lockable, row.item)
            for row in SESSION.scalars(
                select(AllowedItem).where(AllowedItem.chat_id == str(chat_id))
            ).all()
        ]
    finally:
        SESSION.close()


@unit_of_work_guard
def allowed_for(chat_id, lockable):
    """The item list for one locktype, as a set for fast membership checks."""
    key = (str(chat_id), lockable)
    with PERM_LOCK:
        cached = ALLOW_CACHE.get(key)
        if cached is not None:
            return cached
        try:
            items = frozenset(
                row.item
                for row in SESSION.scalars(
                    select(AllowedItem).where(
                        AllowedItem.chat_id == str(chat_id),
                        AllowedItem.lockable == lockable,
                    )
                ).all()
            )
        finally:
            SESSION.close()
        ALLOW_CACHE[key] = items
        return items


@unit_of_work_guard
def set_lock_action(chat_id, lock_type, reason):
    """Store the reason (with its inline action) for one locked type."""
    with PERM_LOCK:
        curr = SESSION.get(Permissions, str(chat_id))
        if not curr:
            curr = Permissions(str(chat_id))
        try:
            actions = json.loads(curr.lock_actions or "{}")
        except TypeError, ValueError:
            actions = {}
        if reason:
            actions[lock_type] = str(reason)
        else:
            actions.pop(lock_type, None)
        curr.lock_actions = json.dumps(actions)
        SESSION.add(curr)
        SESSION.flush()
        _cache_permissions(chat_id, ChatLocks.from_row(curr))
        SESSION.commit()


@unit_of_work_guard
def get_lock_action(chat_id, lock_type):
    """The stored reason for one locked type, or an empty string."""
    key = str(chat_id)
    cached = PERM_CACHE.get(key)
    if cached is not None and cached.lock_actions:
        try:
            return json.loads(cached.lock_actions).get(lock_type, "")
        except TypeError, ValueError:
            pass
    try:
        row = SESSION.get(Permissions, key)
        if not row:
            return ""
        try:
            return json.loads(row.lock_actions or "{}").get(lock_type, "")
        except TypeError, ValueError:
            return ""
    finally:
        SESSION.close()
