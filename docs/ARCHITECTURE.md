# Architecture

<p align="center">
  <a href="../README.md"><img alt="Mikobot wordmark" src="assets/wordmark-dark.svg" width="420"></a>
</p>

Back to [README](../README.md).

![Runtime architecture](assets/architecture.svg)

## Contents

- [Design goals](#design-goals)
- [Process model](#process-model)
- [Core runtime](#core-runtime)
- [Bot and dispatcher](#bot-and-dispatcher)
- [Kurigram client](#kurigram-client)
- [Plugin discovery](#plugin-discovery)
- [Update handling](#update-handling)
- [Persistence](#persistence)
- [Localization](#localization)
- [Chat migration](#chat-migration)
- [Shutdown](#shutdown)
- [Error handling](#error-handling)
- [Deployment topologies](#deployment-topologies)

## Design goals

1. One process, one client. The Kurigram MTProto client handles every Telegram update.
2. No hardcoded identity. The bot name, username and ID come from the connected client's `me`.
3. Secrets never reach the log stream. Redaction happens in the formatter, not in call sites.
4. Trimmable without code changes. Plugin selection is configuration, not editing.
5. One entry point everywhere. Heroku, Docker and VPS all run `python -m Mikobot`.

## Process model

A single `asyncio` event loop is created at import time by `_create_event_loop()` in
`Mikobot/__init__.py`. The Kurigram MTProto `Client` and `Mikobot.events` registry are initialized on it,
and update handling is driven on it. Shutdown stops the client, closes the
shared httpx client, then closes the loop.

## Core runtime

`Mikobot/config.py` and `Mikobot/__init__.py` perform, in order:

1. `_load_local_env()` reads `.env` from the project root without overwriting real environment
   variables.
2. `env_bool()` normalises booleans and raises on a value that is neither truthy nor falsy, so a
   typo such as `DEL_CMDS=maybe` fails loudly instead of silently becoming `False`.
3. Integer and list variables are validated. An unparsable `OWNER_ID` raises immediately.
4. `RedactingFormatter` is attached to the root logger. The `httpx` and `httpcore` loggers are set
   to `WARNING` because their INFO records embed the full Telegram API URL, including the token.
5. The event loop is built and the Kurigram MTProto client is configured with the `Mikobot.events` registry.
6. `fetch_bot_info()` supplies `BOT_ID`, `BOT_NAME` and `BOT_USERNAME` from `app.me`.
7. The Kurigram `Client` is started and the boot message is sent to the support chat.

### Elevated users

Ranks are configured via environment variables (env-only):

| Rank | Environment variable | Capability |
| --- | --- | --- |
| Owner | OWNER_ID | Full control; always included in dev and sudo users |
| Developer | DEV_USERS | Developer-restricted bot commands |
| Sudo | SUDO_USERS | Sudo/admin-level bot commands (includes developers) |
| Moderator | MOD_USERS | Staff rank for display/listing only (no command-gate bypass) |

## Kurigram MTProto client and events registry

```python
def _default_workers() -> int:
    cpu = os.process_cpu_count() or os.cpu_count() or 1
    return min(32, max(2, cpu * 2))


WORKERS = env_int("WORKERS", _default_workers())
app = Client(
    "bot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=TOKEN,
    workers=WORKERS,
)
```

The Kurigram MTProto client is the sole Telegram runtime in Mikobot. `Mikobot/events.py` provides the
unified `Mikobot.events` registry (`@on_message`, `@on_callback`, `@on_inline_query`,
`@on_chat_join_request`, `@on_chat_member_updated`). Rather than relying on separate dispatchers,
one handler per update type walks the registry in registration order, running permission checks
before handlers and supporting chaining where multiple plugins need to inspect the same update.
Moderation settings and bot state persist directly to PostgreSQL, so the bot state is shared
across restarts and deployments that point at the same database. `WORKERS` can be overridden with
the `WORKERS` environment variable.

## Plugin discovery

`Mikobot/plugins/__init__.py` globs `*.py`, drops `__init__.py`, and applies configuration:

- `LOAD` forces a start order. An unknown name is a fatal error rather than a silent no-op.
- `NO_LOAD` removes modules from the final list.

The resulting list is exported as `ALL_MODULES` and re-exported through `__all__`, which is how
`Mikobot/__main__.py` imports every feature module.

## Update handling

![Update handling flow](assets/update-flow.svg)

| Stage | Mechanism |
| --- | --- |
| Transport | MTProto socket on Kurigram |
| Handler match | `Mikobot.events` registry and `filters` objects |
| Permission gate | `Mikobot/plugins/helper_funcs/chat_status.py` and the rank sets |
| Rate limiting | Per-plugin flood control; no global rate limiter in the dispatch path |
| Execution | Plugin coroutine |
| Reply | Explicitly styled inline buttons |

### Button styling contract

Every inline button call must pass a `style` keyword:

| Style | Meaning | Example |
| --- | --- | --- |
| `ButtonStyle.PRIMARY` | Navigation and neutral actions | pagination, back, close |
| `ButtonStyle.SUCCESS` | Confirming and positive actions | confirm, apply, refresh |
| `ButtonStyle.DANGER` | Destructive actions | delete, ban, purge all |

There is no automated check that every button follows the contract; it is a convention for new
code.

The style is a constructor argument, not a class argument. Declaring
`class EqInlineKeyboardButton(InlineKeyboardButton, style=...)` fails, because Python forwards class
keywords to `__init_subclass__`, which takes no keywords.

## Persistence

![Persistence split](assets/architecture.svg)

| Store | Driver | Contents |
| --- | --- | --- |
| PostgreSQL | SQLAlchemy 2.1, psycopg 3 pooled | Every feature: warns, locks, notes, rules, anti-raid, captcha, federation, filters, disabled commands, users, chats, AFK, whispers, karma, couples, toggles, locale, sangmata, fsub, anime settings |
| Pickle file | `DataStore` | chat and user context across restarts |

MongoDB is gone, anime plugin settings included; see
[MIGRATION-MONGO-TO-SQL.md](MIGRATION-MONGO-TO-SQL.md). The schema table by table is in
[DATABASE.md](DATABASE.md).

`Database/sql/__init__.py` rewrites `postgres://` and `postgresql://` to `postgresql+psycopg://`,
creates the engine with `pool_recycle=1800` and optional `pool_pre_ping` (off by default), then
`create_all_tables()` imports every model module, calls `BASE.metadata.create_all(ENGINE)` and
replays the indexes the modules requested.

The connection pool is sized for the bot's concurrent DB access rather than left at the SQLAlchemy
default of 5 plus 10 overflow. Data helpers run on `asyncio.to_thread` workers (default executor
size follows `WORKERS`), so a busy chat can issue several DB calls at once; with the default pool
left too small, later callers would wait for the full `pool_timeout` and then raise `TimeoutError`.
`DB_POOL_SIZE` defaults to `min(8, (os.cpu_count() or 4) * 2 + 4)`, `DB_MAX_OVERFLOW` defaults to
`4`, and both (plus `DB_POOL_TIMEOUT`) can be overridden via environment variables.

Every data helper is wrapped in `unit_of_work_guard`. `SESSION` is a thread-local scoped session and
the worker threads are reused, so a Session outlives the call that opened it; without the guard, a
helper that staged a row and then raised would leave it pending for the next helper to commit. The
guard runs on the calling thread, since a session belongs to the thread that created it and an event
loop cannot roll back a worker's.

## Localization

Bot replies are hardcoded in English. Per-chat language selection from `/setlang` is stored in
PostgreSQL through `Database/sql/locale_sql.py`.

## Chat migration

A message handler in `Mikobot/__main__.py` matched by `filters.migrate_to_chat_id` and
`filters.migrate_from_chat_id` calls `__migrate__(old, new)` on every module that defines it.
Missing hooks are ignored via `contextlib.suppress`.

## Shutdown

`finally` in `__main__.py` runs a fixed order, each step guarded and logged:

1. `app.stop()` stops the Kurigram client.
2. `state.aclose()` closes the shared httpx client.
3. The thread executor is shut down.
4. The event loop is stopped if still running, then closed.

## Error handling

`error_callback` answers a failed callback query with a short notice and logs the full traceback
through the redacting formatter, so users get feedback and operators get the stack.

## Deployment topologies

| Target | Mechanism |
| --- | --- |
| Heroku worker dyno | `app.json` buildpacks (activestorage-preview for ffmpeg, Python for the bot), `Procfile` worker |
| Docker | Two-stage build, runtime stage `python:3.14-slim` with `ffmpeg`, `libgomp1` |
| VPS | Virtual environment, `python -m Mikobot`, tmux or a process supervisor |
