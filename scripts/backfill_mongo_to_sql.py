"""Backfill migrated MongoDB data into PostgreSQL.

One-shot migration tool for moving data from an old Mongo-backed YaeMiko/MikoBot
instance to the current PostgreSQL schema.

Run with the bot stopped. The script writes in one transaction (except --dry-run),
so it either commits the full backfill or rolls back on a fatal error.

Usage:
    python scripts/backfill_mongo_to_sql.py --dry-run
    python scripts/backfill_mongo_to_sql.py

Environment:
    MONGO_DB_URI / MONGO_URL / MONGO_URI   MongoDB connection string
    DB_NAME                                  Mongo database name (default: MikoDB)
    DATABASE_URL                             PostgreSQL connection string

Dependencies:
    - Project dependencies installed (SQLAlchemy, psycopg)
    - pymongo installed in the same environment:
        python -m pip install pymongo
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Mongo collection -> (field, feature, row_means_on)
# dwelcome/nekomode/karma stored a row to mean OFF; nsfw/sangmata meant ON.
TOGGLE_SOURCES = (
    ("dwelcome", "chat_id_toggle", "welcome", False),
    ("nekomode", "chat_id_toggle", "nekomode", False),
    ("nsfw", "chat_id", "nsfw", True),
    ("sangmata", "chat_id_toggle", "sangmata", True),
)


@dataclass
class Stats:
    written: int = 0
    skipped: int = 0
    warnings: list[str] = field(default_factory=list)

    def warn(self, message: str) -> None:
        self.warnings.append(message)
        print(f"  warning: {message}", file=sys.stderr)


class NullSession:
    """Counts rows that would be written during --dry-run."""

    def __init__(self) -> None:
        self.would_write = 0

    def merge(self, instance):
        self.would_write += 1
        return instance

    def add(self, instance):
        self.would_write += 1
        return instance

    def flush(self) -> None:
        pass

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass


def _env(*names: str) -> str | None:
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return None


def _normalize_pg_uri(uri: str) -> str:
    if uri.startswith("postgres://"):
        return uri.replace("postgres://", "postgresql+psycopg://", 1)
    if uri.startswith("postgresql://"):
        return uri.replace("postgresql://", "postgresql+psycopg://", 1)
    return uri


def mongo_db():
    try:
        from pymongo import MongoClient
    except Exception as exc:
        sys.exit(
            "pymongo is required for migration. Install it with "
            "`python -m pip install pymongo` "
            f"(import error: {exc})"
        )

    uri = _env("MONGO_DB_URI", "MONGO_URL", "MONGO_URI")
    if not uri:
        sys.exit(
            "MongoDB URI is not set (expected MONGO_DB_URI, MONGO_URL, or MONGO_URI)"
        )
    db_name = os.environ.get("DB_NAME", "MikoDB")
    return MongoClient(uri)[db_name]


def load_models():
    """Import SQL models and return a session (connects to PostgreSQL)."""
    global AnimeGroupSetting, AnimeToken, ChatLocale, ChatToggle, Couple, ForceSub
    global Karma, SangmataUser, Whisper, create_all_tables

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from Database.sql import create_all_tables
    from Database.sql.anime_sql import AnimeGroupSetting, AnimeToken
    from Database.sql.fsub_sql import ForceSub
    from Database.sql.karma_sql import Couple, Karma
    from Database.sql.locale_sql import ChatLocale
    from Database.sql.sangmata_sql import SangmataUser
    from Database.sql.toggle_sql import ChatToggle
    from Database.sql.whispers_sql import Whisper

    uri = _env("DATABASE_URL")
    if not uri:
        sys.exit("DATABASE_URL is not set")

    engine = create_engine(_normalize_pg_uri(uri), future=True)
    create_all_tables()
    return sessionmaker(bind=engine, future=True)()


def _safe_str(value, field_name: str, stats: Stats):
    if value is None:
        stats.warn(f"missing {field_name}")
        return None
    return str(value)


def _iter_collection(collection, stats: Stats):
    try:
        for doc in collection.find({}):
            yield doc
    except Exception as exc:
        stats.warn(f"failed reading collection {collection.name}: {exc}")


def backfill_whispers(mongo, session, stats: Stats) -> None:
    for doc in _iter_collection(mongo["whisper"], stats):
        whisper_id = doc.get("WhisperId")
        data = doc.get("whisperData")
        if not whisper_id or data is None:
            stats.skipped += 1
            stats.warn(f"whisper: skipped malformed doc with keys={list(doc.keys())}")
            continue
        session.merge(Whisper(whisper_id, data))
        stats.written += 1


def backfill_locale(mongo, session, stats: Stats) -> None:
    for doc in _iter_collection(mongo["locale"], stats):
        chat_id = doc.get("chat_id")
        lang = doc.get("lang")
        if chat_id is None or not lang:
            stats.skipped += 1
            continue
        session.merge(ChatLocale(chat_id=str(chat_id), lang=lang))
        stats.written += 1


def backfill_toggles(mongo, session, stats: Stats) -> None:
    for collection, mongo_field, feature, row_means_on in TOGGLE_SOURCES:
        for doc in _iter_collection(mongo[collection], stats):
            value = doc.get(mongo_field)
            if value is None:
                stats.skipped += 1
                continue
            enabled = bool(value) if row_means_on else False
            session.merge(ChatToggle(str(value), feature, enabled))
            stats.written += 1


def backfill_karma(mongo, session, stats: Stats) -> None:
    for doc in _iter_collection(mongo["karma"], stats):
        chat_id = doc.get("chat_id")
        if chat_id is None:
            stats.skipped += 1
            continue
        chat_id = str(chat_id)
        for name, entry in (doc.get("karma") or {}).items():
            if not isinstance(entry, dict):
                stats.skipped += 1
                continue
            session.merge(Karma(chat_id, str(name), int(entry.get("karma", 0) or 0)))
            stats.written += 1

    for doc in _iter_collection(mongo["couple"], stats):
        chat_id = doc.get("chat_id")
        if chat_id is None:
            stats.skipped += 1
            continue
        chat_id = str(chat_id)
        for date, pair in (doc.get("couple") or {}).items():
            if not isinstance(pair, dict):
                stats.skipped += 1
                continue
            c1 = pair.get("c1_id")
            c2 = pair.get("c2_id")
            if c1 is None or c2 is None:
                stats.skipped += 1
                continue
            session.merge(Couple(chat_id, str(date), int(c1), int(c2)))
            stats.written += 1


def backfill_sangmata(mongo, session, stats: Stats) -> None:
    for doc in _iter_collection(mongo["sangmata"], stats):
        user_id = doc.get("user_id")
        if user_id is None:
            stats.skipped += 1
            continue
        session.merge(
            SangmataUser(
                int(user_id),
                doc.get("username"),
                doc.get("first_name"),
                doc.get("last_name"),
            )
        )
        stats.written += 1


def backfill_fsub(mongo, session, stats: Stats) -> None:
    for doc in _iter_collection(mongo["force_sub"], stats):
        chat_id = doc.get("chat_id")
        channel = doc.get("channel")
        if chat_id is None or not channel:
            stats.skipped += 1
            continue
        session.merge(ForceSub(str(chat_id), str(channel)))
        stats.written += 1


def backfill_anime(mongo, session, stats: Stats) -> None:
    """Port anime collections into anime_group_settings / anime_tokens."""
    membership = {
        "SFW_GROUPS": "SFW_GRPS",
        "AIRING_GROUPS": "AG",
        "CRUNCHY_GROUPS": "CG",
        "SUBSPLEASE_GROUPS": "SG",
        "HEADLINES_GROUPS": "HD",
        "MAL_HEADLINES_GROUPS": "MHD",
    }
    for collection, name in membership.items():
        for doc in _iter_collection(mongo[collection], stats):
            chat_id = doc.get("id", doc.get("_id"))
            if chat_id is None:
                stats.skipped += 1
                continue
            session.merge(AnimeGroupSetting(name, str(chat_id), "on", "1"))
            stats.written += 1

    for collection, name, fields in (
        ("GROUPS", "GROUPS", ("grp",)),
        ("HEADLINES_GROUPS", "HD", ("pin", "unpin", "next_unpin")),
        ("MAL_HEADLINES_GROUPS", "MHD", ("pin", "unpin", "next_unpin")),
    ):
        for doc in _iter_collection(mongo[collection], stats):
            chat_id = doc.get("_id", doc.get("id"))
            if chat_id is None:
                stats.skipped += 1
                continue
            for field_name in fields:
                if field_name in doc:
                    session.merge(
                        AnimeGroupSetting(
                            name, str(chat_id), field_name, doc[field_name]
                        )
                    )
                    stats.written += 1

    for doc in _iter_collection(mongo["IGNORED_USERS"], stats):
        user_id = doc.get("_id")
        if user_id is None:
            stats.skipped += 1
            continue
        session.merge(AnimeGroupSetting("IGNORE", str(user_id), "on", "1"))
        stats.written += 1

    for doc in _iter_collection(mongo["CONNECTED_CHANNELS"], stats):
        chat_id = doc.get("_id")
        if chat_id is None:
            stats.skipped += 1
            continue
        session.merge(
            AnimeGroupSetting("CC", str(chat_id), "usr", None, user_id=doc.get("usr"))
        )
        stats.written += 1

    for doc in _iter_collection(mongo["GROUP_UI"], stats):
        chat_id = doc.get("_id")
        if chat_id is None:
            stats.skipped += 1
            continue
        chat_id = str(chat_id)
        for field_name in ("bl", "cs"):
            session.merge(
                AnimeGroupSetting("GUI", chat_id, field_name, doc.get(field_name))
            )
            stats.written += 1

    for doc in _iter_collection(mongo["AUTH_USERS"], stats):
        user_id = doc.get("id")
        token = doc.get("token")
        if user_id is None or not token:
            stats.skipped += 1
            continue
        session.merge(AnimeToken(int(user_id), token))
        stats.written += 1


STEPS = (
    ("whispers", backfill_whispers),
    ("locale", backfill_locale),
    ("toggles", backfill_toggles),
    ("karma/couples", backfill_karma),
    ("sangmata", backfill_sangmata),
    ("force-subscribe", backfill_fsub),
    ("anime", backfill_anime),
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="read MongoDB and report what would be written without touching PostgreSQL",
    )
    parser.add_argument(
        "--only",
        choices=[name for name, _ in STEPS],
        action="append",
        help="run only selected migration step(s); can be passed multiple times",
    )
    args = parser.parse_args()

    mongo = mongo_db()
    session = NullSession() if args.dry_run else load_models()
    stats = Stats()
    selected = set(args.only or [name for name, _ in STEPS])

    print("starting migration" + (" (dry-run)" if args.dry_run else ""))
    try:
        for name, step in STEPS:
            if name not in selected:
                continue
            before = stats.written
            before_skipped = stats.skipped
            step(mongo, session, stats)
            print(
                f"- {name}: {stats.written - before} rows"
                + (
                    f", skipped {stats.skipped - before_skipped}"
                    if stats.skipped != before_skipped
                    else ""
                )
            )
    except Exception:
        session.rollback()
        print("migration failed; transaction rolled back", file=sys.stderr)
        raise

    if args.dry_run:
        print(
            f"dry-run complete: {session.would_write} rows would be upserted, {stats.skipped} skipped"
        )
    else:
        session.commit()
        print(
            f"migration complete: {stats.written} rows upserted, {stats.skipped} skipped"
        )

    if stats.warnings:
        print(f"warnings: {len(stats.warnings)} (see stderr output above)")

    print(
        "note: disabled commands (DC) are not migrated from Mongo because /disable "
        "already used PostgreSQL storage."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
