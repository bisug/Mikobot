# Database architecture

<p align="center">
  <a href="../README.md"><img alt="Mikobot wordmark" src="assets/wordmark-dark.svg" width="420"></a>
</p>

Back to [README](../README.md).

## Contents

- [The one store](#the-one-store)
- [Connection and pool](#connection-and-pool)
- [What a message costs](#what-a-message-costs)
- [Unit of work](#unit-of-work)
- [Module to table map](#module-to-table-map)
- [Domain map](#domain-map)
- [Indexes](#indexes)
- [Identity and directory](#identity-and-directory)
- [Moderation and safety](#moderation-and-safety)
- [Federation and subscriptions](#federation-and-subscriptions)
- [Chat behaviour](#chat-behaviour)
- [Stored content](#stored-content)
- [Karma and couples](#karma-and-couples)
- [Referential integrity](#referential-integrity)
- [Schema evolution](#schema-evolution)

Diagrams are Mermaid and render on GitHub and in VS Code preview.

## The one store

PostgreSQL is the only persistent store. `Database/sql/` holds 29 model modules; 28 of them declare
56 tables, created by SQLAlchemy 2.1.8 over psycopg 3. MongoDB was retired once the last plugin
moved across; see [MIGRATION-MONGO-TO-SQL.md](MIGRATION-MONGO-TO-SQL.md). The `Extra/` fonts and the
pickle `DataStore` are files, not tables.

There is no migration tool and no version table. `create_all_tables()` in
`Database/sql/__init__.py` imports every model module first, then calls
`BASE.metadata.create_all(ENGINE)` and replays the indexes the modules requested. Adding a column
to a table that already exists needs the hand-written `ALTER TABLE` described in
[Schema evolution](#schema-evolution).

## Connection and pool

```mermaid
flowchart TD
    plugin["Plugin handler"] -->|await| loop["asyncio event loop"]
    loop -->|asyncio.to_thread| helper["Database/sql helper<br/>@unit_of_work_guard"]
    helper --> session["UnitOfWorkSession<br/>thread-local session"]
    session --> engine["SQLAlchemy Engine<br/>QueuePool, pre_ping, recycle 1800"]
    engine -->|psycopg 3| pg[("PostgreSQL")]
```

| Setting | Where it comes from | Default |
| --- | --- | --- |
| Connection URL | `DATABASE_URL` through `DB_URI` | required |
| Driver | `postgres://` and `postgresql://` rewritten to `postgresql+psycopg://` in `Database/sql/__init__.py` | psycopg 3 |
| `pool_size` | `DB_POOL_SIZE` | `min(8, cpu * 2 + 4)` |
| `max_overflow` | `DB_MAX_OVERFLOW` | `4` |
| `pool_timeout` | `DB_POOL_TIMEOUT` | `30` seconds |
| `pool_pre_ping` | `DB_PRE_PING` | `False` |
| `pool_recycle` | hard coded | `1800` seconds |
| `client_encoding` | hard coded | `utf8` |
| `statement_timeout` | `DB_STATEMENT_TIMEOUT_MS` | `5000` ms |
| `lock_timeout` | `DB_LOCK_TIMEOUT_MS` | `2000` ms |
| `idle_in_transaction_session_timeout` | `DB_IDLE_IN_TRANSACTION_MS` | `30000` ms |
| `connect_timeout` | `DB_CONNECT_TIMEOUT` | `10` seconds |
| `keepalives` | hard coded | on, 30s idle, 10s interval, 3 probes |
| `application_name` | hard coded | `mikobot` |

`pool_pre_ping` costs a round trip on every checkout and the message handlers check
out several times per update, which is why it is off by default; `pool_recycle` already
retires connections before a host drops them. The three timeouts are set through
`connect_args` so a slow query, a contended lock and an abandoned transaction each give
the connection back instead of holding it until `pool_timeout` becomes a `TimeoutError`.

The pool is sized from the worker count because helpers run on `asyncio.to_thread` threads, of
which there can be up to `min(32, cpu + 4)`. The SQLAlchemy default of 5 plus 10 overflow was
reached by one busy chat, after which every further caller waited out `pool_timeout` and raised
`TimeoutError`, which reads as a slow database and is really queueing.

The pool also has to stay under the server's own limit. The Aiven plan for this database allows
20 connections, and the background workers of the server take a few of them, so 15 are left for a
role. The pool asked for 20 plus 20 overflow, and the server answered the extra checkout with
"sorry, too many clients already", which left the checkout waiting on the socket instead of
failing. Eight plus four keeps the bot at twelve connections and leaves room for the other
application that shares the database.

`connect_timeout` bounds a connect that stalls. Without it the socket waits for the operating
system to give up, which can be minutes, and the start up blocks on it with no log line. The
keepalive probes cover the same case for a connection that dies while it is idle: the peer is
probed every 30 seconds and three missed probes end the connection, so a broken socket fails the
query that used it instead of stalling the worker that holds it.

Every statement is counted by shape and the mix is logged every `DB_STATEMENT_LOG_EVERY`
statements. Round trips are what a message path costs, so the query count is the number worth
watching: `top_statements()` returns the same ranking on demand.

## What a message costs

Four handlers are registered for every group message, and each one used to open a unit of
work per lookup. What they touch now:

| Handler | Reads | Cost |
| --- | --- | --- |
| `check_flood` | antiflood limit, timer, clearflood from `CHAT_FLOOD`, `is_approved` | no query unless the approval cache misses |
| `del_blacklist` | blacklist settings and triggers from `CHAT_SETTINGS_BLACKLISTS`, `is_approved` | no query on the usual path |
| `del_lockables` | the `permissions` row, `is_approved` | one query |
| `enforce_gban` | the banned user set from `GBANNED_LIST` | no query unless the user is actually banned |

Two caches do the work. `CHAT_FLOOD` holds `(user_id, count, limit, timer, clearflood)` for
every row of `antiflood`, refreshed by the settings commands and reloaded at startup, so
`get_flood_timer` and `get_clearflood` no longer query a row that was already in memory.
`approve_sql.APPROVED` is a 30 second TTL cache of approval hits; a miss stays a query, so
an approval made by another path is seen rather than remembered as absent.

`locks_sql.PERM_CACHE` holds a `ChatLocks` snapshot per chat, reloaded at startup and
refreshed by `update_lock`, `init_permissions` and `migrate_chat`. An unconfigured chat is
cached as `None`, which is what removed the last per-message query: most groups have no
`permissions` row, so the miss was the common case. The cached value is a dataclass rather
than the ORM row, because a committed row is expired and would try to lazy-load from a
session the helper has already closed.

The per-message handlers reach the database through `asyncio.to_thread`, so a query on a
busy chat occupies a worker thread rather than the event loop.

## Unit of work

```mermaid
sequenceDiagram
    participant P as Plugin handler
    participant G as unit_of_work_guard
    participant S as UnitOfWorkSession
    participant D as PostgreSQL
    P->>G: helper(...)
    G->>S: begin_unit_of_work()
    S-->>G: discard the previous session
    G->>S: run the helper body
    S->>D: SELECT / INSERT / UPDATE
    S->>D: commit()
    G->>S: end_unit_of_work(force=True)
    S->>D: rollback and close
```

Sessions are thread-local and the worker threads are reused, so without a boundary a Session
outlives the call that opened it and a helper that raised would leave staged rows for the next
helper to commit. `unit_of_work_guard` wraps every data helper: it opens a fresh unit of work on
entry and closes it on exit, and `commit()` inside a helper ends that unit of work itself. The
guard runs on the calling thread because a session belongs to the thread that created it.

## Module to table map

| Module | Tables |
| --- | --- |
| `Database/sql/afk_sql.py` | `afk_user` |
| `Database/sql/anime_sql.py` | `anime_group_settings`, `anime_tokens` |
| `Database/sql/antiflood_sql.py` | `antiflood`, `antiflood_settings` |
| `Database/sql/approve_sql.py` | `approval` |
| `Database/sql/blacklist_sql.py` | `blacklist`, `blacklist_settings` |
| `Database/sql/blsticker_sql.py` | `blacklist_stickers`, `blsticker_settings` |
| `Database/sql/bot2bot_sql.py` | `bot_to_bot` |
| `Database/sql/captcha_sql.py` | `captcha_settings`, `captcha_solved` |
| `Database/sql/connection_sql.py` | `access_connection`, `connection`, `connection_history` |
| `Database/sql/cust_filters_sql.py` | `cust_filter_urls`, `cust_filters` |
| `Database/sql/disable_sql.py` | `disabled_commands` |
| `Database/sql/feds_sql.py` | `bans_feds`, `chat_feds`, `feds`, `feds_settings`, `feds_subs` |
| `Database/sql/fsub_sql.py` | `fsub_settings` |
| `Database/sql/global_bans_sql.py` | `gban_settings`, `gbans` |
| `Database/sql/karma_sql.py` | `couple`, `karma` |
| `Database/sql/locale_sql.py` | `chat_locale` |
| `Database/sql/locks_sql.py` | `allowed_items`, `permissions`, `restrictions` |
| `Database/sql/log_channel_sql.py` | `log_channel_setting`, `log_channels` |
| `Database/sql/notes_sql.py` | `note_urls`, `notes` |
| `Database/sql/raid_sql.py` | `raid_chats` |
| `Database/sql/rules_sql.py` | `rules` |
| `Database/sql/sangmata_sql.py` | `sangmata_users` |
| `Database/sql/toggle_sql.py` | `chat_toggles` |
| `Database/sql/topics_sql.py` | `action_topics` |
| `Database/sql/users_sql.py` | `chat_members`, `chats`, `users` |
| `Database/sql/warns_sql.py` | `warn_filters`, `warn_settings`, `warns` |
| `Database/sql/welcome_sql.py` | `clean_service`, `human_checks`, `leave_urls`, `raid_mode`, `welcome_mutes`, `welcome_pref`, `welcome_urls` |
| `Database/sql/whispers_sql.py` | `whispers` |

`userinfo_sql.py` declares no table: it reads `users` and returns the `(name, username)` pair
the ban handlers mention people by.

## Domain map

| Domain | Tables | Example primary keys |
| --- | --- | --- |
| [Identity and directory](#identity-and-directory) | 9 | `users(user_id)`, `chat_members(priv_chat_id)` |
| [Moderation and safety](#moderation-and-safety) | 19 | `warns(user_id, chat_id)`, `blacklist(chat_id, trigger)` |
| [Federation and subscriptions](#federation-and-subscriptions) | 6 | `feds(fed_id)`, `bans_feds(fed_id, user_id)` |
| [Chat behaviour](#chat-behaviour) | 13 | `permissions(chat_id)`, `welcome_pref(chat_id)` |
| [Stored content](#stored-content) | 7 | `notes(chat_id, name)`, `whispers(id)` |
| [Karma and couples](#karma-and-couples) | 2 | `karma(chat_id, name)`, `couple(chat_id, date)` |

The key shape is repeated on purpose: almost every table is `(chat_id, ...)`, and chat keys are
`String` columns (PostgreSQL `TEXT`); a start-up pass widens legacy `VARCHAR(14)` columns. Every
user-keyed table uses a `BIGINT` user id.

## Identity and directory

The two anchor tables and everything that names a user or a chat. `chat_members` is the only table in the schema with declared foreign keys.

```mermaid
erDiagram
    users {
        BIGINT user_id PK
        TEXT username
    }
    chats {
        TEXT chat_id PK
        TEXT chat_name
    }
    chat_members {
        BIGINT priv_chat_id PK
        TEXT chat FK
        BIGINT user FK
    }
    sangmata_users {
        BIGINT user_id PK
        TEXT first_name
        TEXT last_name
        TEXT username
    }
    chat_locale {
        TEXT chat_id PK
        VARCHAR lang "varchar(8)"
    }
    afk_user {
        BIGINT user_id PK
        BOOLEAN is_afk
        TEXT reason
        TIMESTAMP time
    }
    access_connection {
        TEXT chat_id PK
        BOOLEAN allow_connect_to_chat
    }
    connection {
        BIGINT user_id PK
        TEXT chat_id
    }
    connection_history {
        TEXT chat_id PK
        BIGINT user_id PK
        TEXT chat_name
        BIGINT conn_time
    }
```

## Moderation and safety

Bans, filters, flood counters, warns, anti-raid state and the join tables that mark a user as approved, captcha-cleared or verified human.

```mermaid
erDiagram
    gbans {
        BIGINT user_id PK
        TEXT name
        TEXT reason
    }
    gban_settings {
        TEXT chat_id PK
        BOOLEAN setting
    }
    blacklist {
        TEXT chat_id PK
        TEXT trigger PK
    }
    blacklist_settings {
        TEXT chat_id PK
        BIGINT blacklist_type
        BOOLEAN delete_message
        BOOLEAN silent_enabled
        TEXT silent_types
        TEXT value
    }
    blacklist_stickers {
        TEXT chat_id PK
        TEXT trigger PK
    }
    blsticker_settings {
        TEXT chat_id PK
        BIGINT blacklist_type
        TEXT value
    }
    antiflood {
        TEXT chat_id PK
        BOOLEAN clearflood
        BIGINT limit
        BIGINT timer
    }
    antiflood_settings {
        TEXT chat_id PK
        BIGINT flood_type
        TEXT value
    }
    warns {
        TEXT chat_id PK
        BIGINT user_id PK
        BIGINT num_warns
        TEXT_ARRAY reasons
    }
    warn_filters {
        TEXT chat_id PK
        TEXT keyword PK
        TEXT reply
    }
    warn_settings {
        TEXT chat_id PK
        BOOLEAN soft_warn
        BIGINT warn_limit
    }
    approval {
        TEXT chat_id PK
        BIGINT user_id PK
    }
    captcha_settings {
        TEXT chat_id PK
        TEXT button_text
        BOOLEAN enabled
        BOOLEAN kick_enabled
        BIGINT kick_time
        VARCHAR mode "varchar(16)"
        BIGINT mute_time
        BOOLEAN show_rules
    }
    captcha_solved {
        TEXT chat_id PK
        BIGINT user_id PK
    }
    raid_chats {
        TEXT chat_id PK
        BIGINT action_time
        BIGINT auto_antiraid
        BIGINT raid_time
        BIGINT raid_until
    }
    raid_mode {
        TEXT chat_id PK
        INTEGER acttime
        BOOLEAN status
        INTEGER time
    }
    human_checks {
        TEXT chat_id PK
        BIGINT user_id PK
        BOOLEAN human_check
    }
    disabled_commands {
        TEXT chat_id PK
        TEXT command PK
    }
    action_topics {
        TEXT chat_id PK
        BIGINT message_thread_id
    }
```

## Federation and subscriptions

Federations, the chats and users inside them, the per-federation ban list and the channel forced-subscription setting.

```mermaid
erDiagram
    feds {
        TEXT fed_id PK
        TEXT fed_log
        TEXT fed_name
        TEXT fed_rules
        TEXT fed_users
        BIGINT owner_id
    }
    chat_feds {
        TEXT chat_id PK
        TEXT chat_name
        TEXT fed_id
    }
    bans_feds {
        TEXT fed_id PK
        BIGINT user_id PK
        TEXT first_name
        TEXT last_name
        TEXT reason
        INTEGER time
        TEXT user_name
    }
    feds_settings {
        BIGINT user_id PK
        BOOLEAN should_report
    }
    feds_subs {
        TEXT fed_id PK
        TEXT fed_subs PK
    }
    fsub_settings {
        TEXT chat_id PK
        VARCHAR channel "varchar(32)"
    }
```

## Chat behaviour

Locks, welcome and log-channel configuration, rules, disabled features and bot-to-bot modes. One row per chat, keyed on `chat_id`.

```mermaid
erDiagram
    permissions {
        TEXT chat_id PK
        BOOLEAN audio
        BOOLEAN bots
        BOOLEAN button
        BOOLEAN contact
        BOOLEAN document
        BOOLEAN egame
        BOOLEAN forward
        BOOLEAN game
        BOOLEAN gif
        BOOLEAN inline
        BOOLEAN location
        BOOLEAN photo
        BOOLEAN rtl
        BOOLEAN sticker
        BOOLEAN url
        BOOLEAN video
        BOOLEAN voice
    }
    allowed_items {
        TEXT chat_id PK
        VARCHAR item PK "varchar(256)"
        VARCHAR lockable PK "varchar(32)"
    }
    restrictions {
        TEXT chat_id PK
        BOOLEAN media
        BOOLEAN messages
        BOOLEAN other
        BOOLEAN preview
    }
    welcome_pref {
        TEXT chat_id PK
        BIGINT clean_welcome
        BOOLEAN clean_welcome_enabled
        TEXT custom_content
        TEXT custom_leave
        TEXT custom_welcome
        INTEGER leave_type
        BOOLEAN should_goodbye
        BOOLEAN should_welcome
        INTEGER welcome_type
    }
    welcome_urls {
        TEXT chat_id PK
        INTEGER id PK
        TEXT name
        BOOLEAN same_line
        TEXT url
    }
    leave_urls {
        TEXT chat_id PK
        INTEGER id PK
        TEXT name
        BOOLEAN same_line
        TEXT url
    }
    welcome_mutes {
        TEXT chat_id PK
        VARCHAR welcomemutes "varchar(16)"
    }
    clean_service {
        TEXT chat_id PK
        BOOLEAN clean_service
        TEXT service_types
    }
    log_channels {
        TEXT chat_id PK
        TEXT log_channel
    }
    log_channel_setting {
        TEXT chat_id PK
        BOOLEAN log_action
        BOOLEAN log_joins
        BOOLEAN log_leave
        BOOLEAN log_report
        BOOLEAN log_warn
    }
    rules {
        TEXT chat_id PK
        TEXT rules
    }
    chat_toggles {
        TEXT chat_id PK
        VARCHAR feature PK "varchar(16)"
        BOOLEAN enabled
    }
    bot_to_bot {
        TEXT chat_id PK
        VARCHAR allowed
        VARCHAR mode "varchar(16)"
        BOOLEAN skip_review
    }
```

## Stored content

Saved notes, custom filters, anime plugin settings and the one-shot whisper store.

```mermaid
erDiagram
    notes {
        TEXT chat_id PK
        TEXT name PK
        TEXT file
        BIGINT msgtype
        TEXT value
    }
    note_urls {
        TEXT chat_id PK
        BIGINT id PK
        TEXT note_name PK
        TEXT name
        BOOLEAN same_line
        TEXT url
    }
    cust_filters {
        TEXT chat_id PK
        TEXT keyword PK
        TEXT file_id
        INTEGER file_type
        BOOLEAN has_buttons
        BOOLEAN has_media_spoiler
        BOOLEAN is_audio
        BOOLEAN is_document
        BOOLEAN is_image
        BOOLEAN is_sticker
        BOOLEAN is_video
        BOOLEAN is_voice
        TEXT reply
        TEXT reply_text
    }
    cust_filter_urls {
        TEXT chat_id PK
        INTEGER id PK
        TEXT keyword PK
        TEXT name
        BOOLEAN same_line
        TEXT url
    }
    anime_group_settings {
        TEXT chat_id PK
        VARCHAR collection PK "varchar(24)"
        VARCHAR key PK "varchar(32)"
        INTEGER number
        BIGINT user_id
        TEXT value
    }
    anime_tokens {
        BIGINT user_id PK
        TEXT token
    }
    whispers {
        VARCHAR id PK "varchar(32)"
        TIMESTAMP created
        JSONB data
    }
```

## Karma and couples

Karma counters per chat and nickname, and the registered couples of a chat.

```mermaid
erDiagram
    karma {
        TEXT chat_id PK
        VARCHAR name PK "varchar(16)"
        INTEGER karma
    }
    couple {
        TEXT chat_id PK
        VARCHAR date PK "varchar(16)"
        BIGINT c1_id
        BIGINT c2_id
    }
```

## Indexes

Primary keys cover lookups by key. The queries below do not filter on a primary key and had no
index to fall back on, because `create_all` never adds an index to a table it did not create:

| Index | Serves |
| --- | --- |
| `chat_members_user_idx` | `get_user_num_chats` and `get_user_com_chats`, which filter on the user column alone |
| `users_username_lower_idx` | `get_userid_by_name`, which compares `lower(username)` |
| `notes_name_lower_idx` | `get_note` and `rm_note`, which compare `lower(name)` within a chat |
| `connection_chat_id_idx` | `curr_connection`, where the primary key is the user |
| `chat_feds_fed_id_idx` | `chat_feds` `fed_id` filter and deletion queries, which the `chat_id` primary key cannot serve |
| `connection_history_chat_id_idx` | the rename of a chat, which filters the history on the chat |
| `warns_chat_id_idx` | the warnings of a chat, where the primary key starts with the user |
| `feds_subs_sub_idx` | the deletion of a federation, which filters the subscriptions on the subscriber |
| `anime_group_settings_chat_id_idx` | anime settings lookups by chat, not by the composite key |
| `human_checks_chat_id_idx` | `clean_human_checks`, which filters on `chat_id` |
| `whispers_created_idx` | cleanup of expired whispers by creation time |
| `bans_feds_user_idx` | federation ban filters and deletions by user |

The two functional indexes exist because a function breaks the ordering a b-tree index relies
on, so neither `username` nor `name` is reachable through its own primary key.
`ensure_index()` in `Database/sql/__init__.py` runs `CREATE INDEX IF NOT EXISTS` next to the
table it covers.

The modules ask for their indexes while they are imported, and that happens before
`create_all` has made the table. `create_pending_indexes()` replays the list once the tables
exist, so a fresh database gets its indexes on the first start and not the second.

Six unique indexes hold a constraint that the code assumed and the schema did not state. A chat
cannot have two welcome buttons with the same name, a note cannot have two buttons with the
same name, a filter cannot have two buttons with the same name, and two federations cannot
share a name or an owner: the caches keyed by name and by owner hold one entry each, so a
duplicate silently hid a federation.

| Index | Serves |
| --- | --- |
| `welcome_urls_uc` | `welcome_urls` `(chat_id, name)` |
| `leave_urls_uc` | `leave_urls` `(chat_id, name)` |
| `note_urls_uc` | `note_urls` `(chat_id, note_name)` |
| `cust_filter_urls_uc` | `cust_filter_urls` `(chat_id, keyword)` |
| `feds_name_uc`, `feds_owner_uc` | `feds` `fed_name` and `owner_id` |


## Referential integrity

```mermaid
flowchart LR
    chats["chats.chat_id"] -->|"FK, ON UPDATE AND DELETE CASCADE"| members["chat_members.chat"]
    users["users.user_id"] -->|"FK, ON UPDATE AND DELETE CASCADE"| members["chat_members.user"]
    chats -.->|"chat_id column only, no constraint"| chattables["25 tables"]
    users -.->|"user_id column only, no constraint"| usertables["11 tables"]
```

`chat_members` is the only declared relationship in the schema. Both columns carry
`ForeignKey(..., onupdate="CASCADE", ondelete="CASCADE")` and a unique constraint
`_chat_members_uc` on `(chat, user)`. `ON UPDATE CASCADE` means rewriting `chats.chat_id`
propagates to the membership rows; `users_sql.migrate_chat` still sets them one by one.
`rem_chat` deletes the `chats` row and the membership rows cascade with it.

Everything else is a naming convention: 25 tables carry a `chat_id` column and 11 carry a
`user_id` column, and PostgreSQL enforces none of those links. A setting row can outlive the
chat it belongs to, and `rem_chat` leaves it behind. Chat keys are `String` columns now; a start-up
pass widens legacy `VARCHAR(14)` columns to `VARCHAR(64)`. A few migrated user keys still have a
different type:

| Table | Column | Widened from | Widened to |
| --- | --- | --- | --- |
| `log_channel_setting` | `chat_id` | `BIGINT` | text |
| `bans_feds` | `user_id` | text | `BIGINT` |
| `feds` | `owner_id` | text | `BIGINT` |

`feds.fed_id`, `couple.date` and `anime_group_settings.collection` are keys of their own kind,
not chat ids. The four URL tables (`note_urls`, `cust_filter_urls`, `welcome_urls`, `leave_urls`)
put the surrogate `id` inside the composite primary key, so one `id` cannot repeat inside a chat.

## Chat upgrades

Telegram rewrites a chat id when a group becomes a supergroup, so a row keyed on the old id
is orphaned. Every chat keyed module has a `migrate_chat(old, new)`, and the plugin that owns
the data calls it from its `__migrate__` hook.

## Schema evolution

`create_all` and `checkfirst=True` create missing tables but never add a column to one that
already exists. Six modules therefore run a column check at import, reading the live column
list first so the pass is idempotent:

| Module | Table | Columns added |
| --- | --- | --- |
| `antiflood_sql.py` | `antiflood` | every column the model declares that the server lacks |
| `blacklist_sql.py` | `blacklist_settings` | same |
| `raid_sql.py` | `raid_chats` | same |
| `cust_filters_sql.py` | `cust_filters` | same, and it drops the legacy `has_markdown` |
| `welcome_sql.py` | `clean_service` | `service_types` |
| `welcome_sql.py` | `welcome_pref` | `clean_welcome_enabled` |
| `log_channel_sql.py` | `log_channel_setting` | widens `chat_id` from `BIGINT` to `VARCHAR(14)` |

`karma_sql.py` widens the two user id columns of `couple` to `BIGINT`, which the model has
always declared. The table was created with an integer column, which caps a Telegram user id
at 2\*\*31-1, and the ids above that exist.

`feds_sql.py` widens `feds.owner_id` and `bans_feds.user_id` the same way. Both were text
columns while every other user key in the package is a `BIGINT`, and the code compared them
with `int()` in three places. The migration checks that every row holds a number before it
widens the column, and leaves the column alone with a warning if one does not.

The first three also write the column default into the rows that were there before, so an
upgraded row reads as the new default instead of NULL.

`welcome_pref.clean_welcome` used to hold two things: the id of the last welcome message and
the switch that says whether old welcomes are deleted. The switch was stored as 1, and the
reader took a stored 1 for a message id and asked the bot to delete message 1 of the chat.
The switch is `welcome_pref.clean_welcome_enabled` now, and the migration reads the old
column: a row that holds a message id is a chat that had the switch on.

`whispers.id` is `VARCHAR(32)` and not the `VARCHAR(20)` an earlier version declared:
`whispers.py` builds the id with `uuid4().hex`, which PostgreSQL rejects as too long for 20
characters.

`scripts/db_cleanup.sql` holds the rest: the tables from the MongoDB era that no model
declares, and the columns that no model declares any more. Nothing in it runs by itself.
