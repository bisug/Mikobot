<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/wordmark-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/wordmark-light.svg">
  <img alt="YaeMiko wordmark" src="docs/assets/wordmark-dark.svg" width="560">
</picture>

[![Python](https://img.shields.io/badge/python-3.14-blueviolet?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-blueviolet?style=for-the-badge)](https://github.com/bisug/YaeMiko-V2/blob/main/LICENSE)
[![Kurigram](https://img.shields.io/badge/Kurigram-2.2.28-2AABEE?style=for-the-badge&logo=python&logoColor=white)](https://pypi.org/project/Kurigram/)
[![kuricrypt](https://img.shields.io/badge/kuricrypt-0.1.2-2AABEE?style=for-the-badge&logo=rust&logoColor=white)](https://pypi.org/project/kuricrypt/)
[![Docker](https://img.shields.io/badge/docker-multistage-2496ED?style=for-the-badge&logo=docker&logoColor=white)](Dockerfile)
[![Heroku](https://img.shields.io/badge/deploy-heroku-79589F?style=for-the-badge&logo=heroku&logoColor=white)](https://dashboard.heroku.com/apps/new?template=https://github.com/bisug/YaeMiko-V2)
[![Render](https://img.shields.io/badge/deploy-render-46E3B7?style=for-the-badge&logo=render&logoColor=white)](https://dashboard.render.com/blueprint/new)
[![Railway](https://img.shields.io/badge/deploy-railway-1F2A44?style=for-the-badge&logo=railway&logoColor=white)](https://railway.app/new)
[![CI](https://img.shields.io/github/actions/workflow/status/bisug/YaeMiko-V2/ci.yml?branch=main&style=for-the-badge&label=CI&color=4c1)](https://github.com/bisug/YaeMiko-V2/actions/workflows/ci.yml)
[![CodeQL](https://img.shields.io/github/actions/workflow/status/bisug/YaeMiko-V2/codeql.yml?branch=main&style=for-the-badge&label=CodeQL&color=8957e5)](https://github.com/bisug/YaeMiko-V2/actions/workflows/codeql.yml)

[![stars](https://img.shields.io/github/stars/bisug/YaeMiko-V2?style=for-the-badge&logo=github&label=stars)](https://github.com/bisug/YaeMiko-V2/stargazers)
[![forks](https://img.shields.io/github/forks/bisug/YaeMiko-V2?style=for-the-badge&logo=github&label=forks)](https://github.com/bisug/YaeMiko-V2/network/members)
[![issues](https://img.shields.io/github/issues/bisug/YaeMiko-V2?style=for-the-badge&logo=github&label=issues)](https://github.com/bisug/YaeMiko-V2/issues)
[![last-commit](https://img.shields.io/github/last-commit/bisug/YaeMiko-V2?style=for-the-badge&logo=github&label=last%20commit)](https://github.com/bisug/YaeMiko-V2/commits/main)

[![telegram](https://img.shields.io/badge/telegram-bot-2AABEE?style=for-the-badge&logo=telegram&logoColor=white)](https://telegram.org/)

</div>

<p align="center">
  <a href="#highlights">Highlights</a> &nbsp; | &nbsp;
  <a href="#architecture">Architecture</a> &nbsp; | &nbsp;
  <a href="#tech-stack">Tech stack</a> &nbsp; | &nbsp;
  <a href="#system-requirements">Requirements</a> &nbsp; | &nbsp;
  <a href="#plugin-catalogue">Plugins</a> &nbsp; | &nbsp;
  <a href="#configuration">Configuration</a> &nbsp; | &nbsp;
  <a href="#deployment">Deployment</a> &nbsp; | &nbsp;
  <a href="docs/DEPLOYMENT.md">Full deploy guide</a> &nbsp; | &nbsp;
  <a href="docs/ARCHITECTURE.md">Deep dive</a>
</p>

---

# YaeMiko

**YaeMiko** is a modular Telegram group management bot powered by the
[Kurigram](https://docs.kurigram.live/) MTProto client and `Mikobot.events` registry. It targets Python 3.14, stores chat
state in PostgreSQL, and ships 62 plugin modules.

| | |
| --- | --- |
| **Runtime** | Python 3.14.10, single `asyncio` event loop |
| **Telegram** | Kurigram 2.2.28 on MTProto with `Mikobot.events` registry |
| **Storage** | PostgreSQL 18 through SQLAlchemy 2.1 |
| **Modules** | 62 auto-discovered plugins under `Mikobot/plugins` |
| **Requirements** | 512 MB RAM minimum, 1 GB recommended, Python 3.14.10 |
| **Deployment** | Render, Railway, Heroku, Docker, or a bare VPS |
| **Checks** | CI compile, lint, unit, JSON and whitespace gates, weekly CodeQL, Dependabot updates |

> **Maintained fork.** This repository is the main home of YaeMiko and is forked from
> [Infamous-Hydra/YaeMiko](https://github.com/Infamous-Hydra/YaeMiko). Upstream remains credited
> under [Credits](#credits) and in the MIT [LICENSE](LICENSE).

---

## Highlights

- **Pure MTProto runtime.** Uses the Kurigram MTProto client and `Mikobot.events` registry for all
  Telegram updates.
- **Semantic inline buttons.** Buttons use explicit styles: `PRIMARY` for navigation, `SUCCESS`
  for confirming actions, `DANGER` for destructive actions.
- **Shared HTTP client and durable state.** `Mikobot.state` holds one `httpx.AsyncClient`, and chat
  settings live in PostgreSQL rather than process memory, so a dyno bounce does not lose moderation
  state. Plugins that fan out messages throttle their own sends.
- **Token-safe logging.** A `RedactingFormatter` strips anything shaped like a bot token, and the
  `httpx` and `httpcore` loggers are pinned to `WARNING` because their INFO output contains the
  full Telegram API URL.
- **One store.** Everything lives in PostgreSQL: chat state, users, AFK, whispers, karma,
  couples, per-chat toggles, locale, force-subscribe and the anime plugin's group settings.
  MongoDB was removed; see [docs/MIGRATION-MONGO-TO-SQL.md](docs/MIGRATION-MONGO-TO-SQL.md).
- **Anti-abuse toolkit.** AntiRaid temporarily bans each new member while a raid is active; CAPTCHA
  gates new members with a button, a text prompt, or a math question, and can verify pending join
  requests. Flood limits accept per-type durations, and blocklists match user, chat, or channel.
- **Lock allowlists.** A lock only applies to the types you list, so locking `sticker` no longer
  silences text as a side effect.
- **Command approvals.** Bot-initiated setting changes need admin approval before they apply, and
  an anonymous admin must confirm a ban through a button.
- **Self-service.** `/echo`, `/say` and `/broadcast` relay messages, and `/export`, `/import` and
  `/reset` move a chat's configuration in and out as JSON.
- **Forum support.** Topics are created and routed per action topic, so each action can have its own
  thread in a forum supergroup.
- **Deploy anywhere.** The same `python -m Mikobot` entry point runs on Render, Railway, Heroku, in
  the multi-stage Docker image, or on a plain VPS. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).
- **Modular by drop-in.** Plugins are discovered with `glob`; `LOAD` controls ordering and
  `NO_LOAD` excludes modules, so no code change is needed to trim the bot.

---

## Architecture

![YaeMiko runtime architecture](docs/assets/architecture.svg)

Full walkthrough: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Schema of the 56 tables:
[docs/DATABASE.md](docs/DATABASE.md).

PostgreSQL is the only store. MongoDB was retired after every feature moved across:
[docs/MIGRATION-MONGO-TO-SQL.md](docs/MIGRATION-MONGO-TO-SQL.md).

| Layer | Path | Responsibility |
| --- | --- | --- |
| Entry point | [`Mikobot/__main__.py`](Mikobot/__main__.py) | Handler registration, plugin discovery, chat migration, graceful shutdown |
| Core runtime | [`Mikobot/__init__.py`](Mikobot/__init__.py) | Configuration, logging, event loop, Kurigram client |
| Plugin bus | [`Mikobot/events.py`](Mikobot/events.py) | Registers Kurigram handlers behind one signature |
| HTTP client | [`Mikobot/state.py`](Mikobot/state.py) | One shared `httpx.AsyncClient` with HTTP/2 and a 20 second timeout |
| Plugins | [`Mikobot/plugins`](Mikobot/plugins) | 62 feature modules, auto-discovered |
| SQL layer | [`Database/sql`](Database/sql) | 29 SQLAlchemy model modules, 56 tables, backed by PostgreSQL; see [docs/DATABASE.md](docs/DATABASE.md) |
| Shared helpers | [`Mikobot/utils`](Mikobot/utils), [`Mikobot/plugins/helper_funcs`](Mikobot/plugins/helper_funcs) | Caching, custom filters, error capture, message parsing, readable sizes |
| Static assets | [`Extra`](Extra) | Fonts and default avatars |

### Startup sequence

1. `Mikobot/__init__.py` loads `.env` when present, then reads configuration from the environment
   when `ENV` is truthy, otherwise from [`variables.py`](variables.py).
2. Logging is configured with token redaction, a stream handler, and an optional rotating file
   handler.
3. The `asyncio` event loop is created and the Kurigram `Client` is initialized with the
   `Mikobot.events` registry.
4. `Mikobot/__main__.py` starts the Kurigram client and reads `BOT_ID`, `BOT_NAME` and
   `BOT_USERNAME` from `client.me`, so the display name is never hardcoded.
5. It imports every module listed by `ALL_MODULES`, registers the core handlers and installs the
   `Mikobot.events` registry on the client.
6. A boot message is pushed to the support chat.
7. On exit the Kurigram client, the httpx client, the thread executor and the loop are closed in
   order.

---

## Update handling flow

![Update handling flow](docs/assets/update-flow.svg)

Every update travels the same path: transport, handler match, permission gate, rate limiter,
execution. Persistence, reply construction and error handling wrap that flow.

---

## Tech stack

### Language and runtime

| Component | Version | Link |
| --- | --- | --- |
| Python | 3.14.10 | [python.org](https://www.python.org/) |
| ffmpeg and libgomp1 | system packages | Frame extraction and ONNX Runtime |
| asyncio event loop | stdlib | [docs](https://docs.python.org/3/library/asyncio.html) |
| Pinned interpreter | `python-3.14.10` | [.python-version](.python-version) |

### Telegram clients

| Component | Version | Link |
| --- | --- | --- |
| Kurigram | 2.2.28 | [PyPI](https://pypi.org/project/Kurigram/) |
| kuricrypt | 0.1.2 | [PyPI](https://pypi.org/project/kuricrypt/) |
| DataStore | [`Mikobot/utils/persistence.py`](Mikobot/utils/persistence.py) | Pickle backed store for chat and user context |

### Data stores

| Component | Version | Link |
| --- | --- | --- |
| PostgreSQL | 18 | [postgresql.org](https://www.postgresql.org/) |
| SQLAlchemy | 2.1.8 | [sqlalchemy.org](https://www.sqlalchemy.org/) |
| psycopg (binary, pool) | 3.3.9 | [psycopg.org](https://www.psycopg.org/) |

### HTTP, media and processing

| Component | Version | Purpose | Link |
| --- | --- | --- | --- |
| httpx with HTTP/2 | 0.28.1 | Shared async HTTP client | [PyPI](https://pypi.org/project/httpx/) |
| Pillow | 13.0.0 | Image composition and text rendering | [PyPI](https://pypi.org/project/pillow/) |
| ONNX Runtime | 1.32.0 | NSFW detection inference | [PyPI](https://pypi.org/project/onnxruntime/) |
| opennsfw-onnx | 0.1.0 | Pre-trained NSFW classifier | [PyPI](https://pypi.org/project/opennsfw-onnx/) |
| beautifulsoup4 | 4.15.0 | HTML scraping for search modules | [PyPI](https://pypi.org/project/beautifulsoup4/) |
| cachetools | 8.0.0 | Short-lived caching in hot paths | [PyPI](https://pypi.org/project/cachetools/) |
| pyrate-limiter | 4.5.1 | Extra outbound throttling | [PyPI](https://pypi.org/project/pyrate-limiter/) |
| psutil | 7.2.2 | Runtime and host stats for `/alive` | [PyPI](https://pypi.org/project/psutil/) |
| speedtest-cli | 2.1.3 | Bandwidth checks | [PyPI](https://pypi.org/project/speedtest-cli/) |
| Telegraph | 2.2.0 | Image hosting for `/telegraph` | [PyPI](https://pypi.org/project/telegraph/) |
| uvloop | 0.23.0 | Event loop for the polling process, skipped on Windows | [PyPI](https://pypi.org/project/uvloop/) |
| ffmpeg | system package | Media muxing in the Docker image | [ffmpeg.org](https://ffmpeg.org/) |

### Text and localization

| Component | Version | Purpose | Link |
| --- | --- | --- | --- |
| Unidecode | 1.4.0 | Transliteration for search and fonts | [PyPI](https://pypi.org/project/unidecode/) |
| humanize | 4.16.0 | Relative timestamps | [PyPI](https://pypi.org/project/humanize/) |

### Tooling

| Tool | Purpose | Link |
| --- | --- | --- |
| GitHub Actions CI | Compile, unit tests, JSON validation, whitespace, Docker build | [ci.yml](.github/workflows/ci.yml) |
| CodeQL | Weekly and push security scanning | [codeql.yml](.github/workflows/codeql.yml) |
| Dependabot | Weekly pip and Actions updates | [dependabot.yml](.github/dependabot.yml) |
| pytest | Modular test suite | [tests/](tests/) |

---

## System requirements

![System requirement tiers](docs/assets/requirements-tiers.svg)

Full detail, including database sizing, bandwidth, how to measure your own instance, and how to
scale down: [docs/SYSTEM-REQUIREMENTS.md](docs/SYSTEM-REQUIREMENTS.md).

| | Minimum | Recommended | Best |
| --- | --- | --- | --- |
| **CPU** | 1 shared vCPU | 1 dedicated vCPU | 2 dedicated vCPU |
| **RAM** | 512 MB | 1 GB | 2 GB |
| **Disk** | 5 GB | 10 GB | 20 GB |
| **Swap** | 1 GB | none needed | none needed |
| **OS** | Debian 12, Ubuntu 24.04, or any Docker host | same | same |
| **Python** | 3.14.10 | 3.14.10 | 3.14.10 |
| **Network** | 1 Mbps up, 5 GB per month | 10 Mbps up, 100 GB | 25 Mbps up, unmetered |
| **Groups** | 1 to 3 | 10 to 30 | 100 or more |
| **Platform fit** | Render `0.5c-512mb` | Render `1c-2g`, Railway, 1 GB VPS | 2 GB VPS |

System packages on a bare metal install:

```bash
sudo apt-get install -y ffmpeg libgomp1
```

`ffmpeg` is required for frame extraction in the anti-NSFW check and for anime thumbnails.
`libgomp1` is the OpenMP runtime ONNX Runtime links against. The [Dockerfile](Dockerfile) installs
both in the runtime stage.

The RAM figures are estimates, not measurements of a live bot. To size your own instance, read the
peak rather than the current usage:

```bash
grep VmHWM /proc/$(pgrep -f "python -m Mikobot" | head -1)/status
```


---

## Repository layout

```text
YaeMiko/
├── Mikobot/                     Application package
│   ├── __init__.py              Config, logging, event loop, Kurigram client
│   ├── __main__.py              Handler registration and entry point
│   ├── events.py                Kurigram handler registration helpers and events registry
│   ├── state.py                 Shared httpx client
│   ├── elevated_users.json      Runtime elevated user additions
│   ├── plugins/                 62 feature modules + helper_funcs
│   └── utils/                   Caching, filters, error capture, parsing
├── Database/
│   └── sql/                     29 SQLAlchemy model modules
├── Infamous/                    Static start and repo keyboards
├── Extra/                       Fonts and default images
├── tests/                       unittest regression suite
├── docs/                        Documentation and SVG diagrams
│   ├── ARCHITECTURE.md
│   ├── CONFIGURATION.md
│   ├── DATABASE.md
│   ├── DEPLOYMENT.md
│   ├── kurigram-migration.md
│   ├── MIGRATION-MONGO-TO-SQL.md
│   ├── PLUGINS.md
│   ├── SYSTEM-REQUIREMENTS.md
│   └── assets/
│       ├── architecture.svg
│       ├── deploy-paths.svg
│       ├── requirements-tiers.svg
│       ├── update-flow.svg
│       ├── wordmark-dark.svg
│       └── wordmark-light.svg
├── .github/workflows/           CI and CodeQL
├── app.json                     Heroku app manifest
├── render.yaml                  Render blueprint, worker plus Postgres
├── railway.json                 Railway config, Dockerfile and restart policy
├── Dockerfile                   Multi-stage image
├── .slugignore                  Files excluded from the Heroku slug
├── Procfile                     Heroku worker entry
├── pyproject.toml               Project metadata and dependencies
├── requirements.txt             Pinned dependencies
├── uv.lock                      Deterministic dependency lockfile
└── variables.py                 Fallback configuration for non ENV setups
```

---

## Plugin catalogue

62 modules are discovered automatically. Per module summaries live in
[docs/PLUGINS.md](docs/PLUGINS.md).

| Group | Modules |
| --- | --- |
| Moderation | `admin`, `antiraid`, `ban`, `blacklist`, `blacklist_stickers`, `feds`, `flood`, `gban`, `locks`, `mute`, `purge`, `unbanall`, `warns`, `zombies` |
| Chat control | `approve`, `bot2bot`, `botadmins`, `captcha`, `chatadmin`, `connection`, `cust_filters`, `disable`, `fsub`, `nekomode`, `rules`, `settings_export`, `topics` |
| Welcome and identity | `afk`, `newuserinfo`, `notes`, `users`, `welcome`, `whispers` |
| Fun and media | `cosplay`, `couple`, `echo`, `extra`, `fun`, `hyperlink`, `imagegen`, `sangmata`, `stickers`, `telegraph` |
| Information | `alive`, `info`, `karma`, `log_channel`, `ping`, `speedtest` |
| Search and translation | `bug`, `instadl`, `pkang`, `quotely`, `reverse`, `search`, `tr` |
| Reference data | `anime`, `antinsfw`, `disasters`, `genshin`, `pokedex`, `sports` |

`LOAD` forces a start order and `NO_LOAD` skips modules entirely. Both accept a space-separated list
of module file names without the `.py` suffix.

---

## Configuration

Two configuration paths exist.

**Environment driven.** Set `ENV` to any truthy value and every value is read from the process
environment or a `.env` file in the project root. This is the Heroku and Docker path.

**File driven.** Leave `ENV` unset and values come from [`variables.py`](variables.py).

Full reference with defaults and elevated user ranks:
[docs/CONFIGURATION.md](docs/CONFIGURATION.md).

### Required

| Variable | Description | Example |
| --- | --- | --- |
| `API_ID` | Telegram API ID from [my.telegram.org](https://my.telegram.org/apps) | `123456` |
| `API_HASH` | Telegram API hash from the same page | `0123456789abcdef0123456789abcdef` |
| `TOKEN` | Bot token from [@BotFather](https://t.me/BotFather) | `123456:AA...` |
| `OWNER_ID` | Your numeric Telegram user ID | `123456789` |
| `DATABASE_URL` | PostgreSQL connection string | `postgresql://user:pass@host:5432/db` |
| `EVENT_LOGS` | Channel ID for bot-level event logs | `-1001234567890` |
| `MESSAGE_DUMP` | Dump chat ID for archived messages | `-1001234567890` |
| `SUPPORT_CHAT` | Support group username without the `@` | `MySupportGroup` |
| `SUPPORT_ID` | Support group numeric ID | `-1001234567890` |

### Optional

| Variable | Default | Description |
| --- | --- | --- |
| `DEV_USERS` | empty | Space-separated sudo user IDs |
| `DRAGONS` | empty | Space-separated sudo user IDs |
| `DEMONS` | empty | Users allowed to run the global ban command |
| `WOLVES` | empty | Whitelisted users that cannot be banned |
| `TIGERS` | empty | Users the bot may never ban |
| `BL_CHATS` | empty | Space-separated blacklisted chat IDs |
| `LOAD` | empty | Force a plugin start order |
| `NO_LOAD` | empty | Skip plugins by file name |
| `DEL_CMDS` | `False` | Delete command messages from unprivileged users |
| `STRICT_GBAN` | `True` | Enforce global bans in new groups |
| `ALLOW_CHATS` | `True` | Accept private chat usage |
| `ALLOW_EXCL` | `False` | Accept excluded chat usage |
| `INFOPIC` | `True` | Use the image info card instead of a text card |
| `LOGGER` | `True` | Unused. Log files are always written; see [Logging](docs/CONFIGURATION.md#logging) |
| `LOG_LEVEL` | `INFO` | Log level: `debug`, `info`, `warn`, `error` |
| `LOG_FORMAT` | `json` | `json` for production, `text` for human-readable local development |
| `ACTIVITY_LOG` | `True` | Log a summary of every incoming update; set to `False` to reduce log volume |
| `BAN_STICKER` | empty | Sticker file ID banned in all groups |
| `TEMP_DOWNLOAD_DIRECTORY` | `./` | Scratch directory for media |

Never commit a filled `.env`. The file is already listed in `.gitignore`.

All application logs come from one shared logger ([`Mikobot/logger.py`](Mikobot/logger.py)).
`LOG_LEVEL` sets the minimum level (default `info`); `LOG_FORMAT=json` emits one JSON object
per entry with `timestamp`, `level`, `message`, `service` and `correlation_id`, while
`LOG_FORMAT=text` renders the same fields for humans. Set `LOG_FORMAT=text` for local
development and leave it at `json` in production. Output is queued so logging never blocks
the bot, and bot tokens and other sensitive values are redacted.

With the default `ACTIVITY_LOG=True`, every incoming update is logged at `INFO` with its
type, chat, sender, and a message/command or callback summary, so you can see everything
the bot handles. Set `ACTIVITY_LOG=False` on very busy bots to cut log volume; errors and
lifecycle messages are always logged regardless.

---

## Deployment

All five targets run the same entry point: `python -m Mikobot`.

![Deployment paths](docs/assets/deploy-paths.svg)

| Target | Blueprint | Cheapest tier | Difficulty |
| --- | --- | --- | --- |
| [Render](#render) | [`render.yaml`](render.yaml) | Paid worker, about 7 USD per month | Easiest |
| [Railway](#railway) | [`railway.json`](railway.json) | Trial credit, then usage based | Easy |
| [Heroku](#heroku) | [`app.json`](app.json) buildpacks | Basic dyno, about 7 USD per month | Easy |
| [VPS](#local-host-or-vps) | systemd unit, see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | From 4 USD per month | Medium |
| Any Docker host | [`Dockerfile`](Dockerfile) | Host dependent | Medium |

Step by step guide for every option, including the full VPS setup with systemd and PostgreSQL:
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

YaeMiko holds a persistent MTProto connection to Telegram and never binds a port. On Render it must
be a background worker, never a web service, or health checks will fail forever.

### Before any platform

| What | Where |
| --- | --- |
| `API_ID`, `API_HASH` | [my.telegram.org/apps](https://my.telegram.org/apps) |
| `TOKEN` | [@BotFather](https://t.me/BotFather) |
| `OWNER_ID` | [userid.bot](https://t.me/userid_bot) |
| PostgreSQL | Provided by the platform, or install it on a VPS |

Full variable list with defaults: [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

### Render

[`render.yaml`](render.yaml) declares a Docker background worker and a Postgres instance.
`DATABASE_URL` is wired through `fromDatabase`, so it is never typed by hand.

<p align="center">
  <a href="https://dashboard.render.com/blueprint/new">
    <img src="https://render.com/images/deploy-to-render-button.svg" alt="Deploy to Render" width="200">
  </a>
</p>

1. Open [dashboard.render.com/blueprint/new](https://dashboard.render.com/blueprint/new) and connect
   `bisug/YaeMiko-V2`.
2. Keep the plan `0.5c-512mb`. Render Free instances cover web services, Postgres and Key Value
   only, so a worker needs a paid plan.
3. Fill the prompted values: `API_ID`, `API_HASH`, `TOKEN`, `OWNER_ID`, `SUPPORT_CHAT`,
   `SUPPORT_ID`, `EVENT_LOGS`, `MESSAGE_DUMP`, and the optional lists.
4. Apply. The first build installs every wheel, so allow 5 to 10 minutes.
5. Send `/start` to the bot.

### Railway

[`railway.json`](railway.json) pins the Dockerfile builder and an `ON_FAILURE` restart policy.

1. Create an empty project at [railway.app/new](https://railway.app/new) and deploy from
   `bisug/YaeMiko-V2`. Railway detects the root Dockerfile automatically.
2. Add a PostgreSQL database. Railway injects `DATABASE_URL`, which the bot already reads.
3. Add the variables listed in [Before any platform](#before-any-platform), with `ENV=True`.
4. Deploy and watch for `Mikobot is starting`.

The container filesystem is ephemeral, so `persistence.pickle` resets on every deploy. Attach a
Railway volume at `/root/Mikobot` to keep it.

### Heroku

The repository ships [`app.json`](app.json), which declares the worker dyno, buildpacks, and every
required environment variable with an inline description. Provision PostgreSQL yourself and set
`DATABASE_URL`; no addon is declared.

<p align="center">
  <a href="https://dashboard.heroku.com/apps/new?template=https://github.com/bisug/YaeMiko-V2">
    <img src="https://www.herokucdn.com/deploy/button.svg" alt="Deploy to Heroku" width="220">
  </a>
</p>

Heroku builds from the buildpacks in [`app.json`](app.json): Active Storage Preview supplies
`ffmpeg`, and `heroku/python` installs dependencies from `uv.lock`. The stack is Heroku-26 and the
worker runs on a Basic dyno. [`Procfile`](Procfile) declares `worker: python -m Mikobot`.

Steps:

1. Create a Telegram application at [my.telegram.org/apps](https://my.telegram.org/apps) for
   `API_ID` and `API_HASH`.
2. Create the bot with [@BotFather](https://t.me/BotFather) for `TOKEN`.
3. Press the deploy button, fill the prompted variables, and confirm the dyno.
4. Verify the startup banner lands in the support chat and that `/start` replies.

### Docker

[`Dockerfile`](Dockerfile) is a two-stage build: a `builder` stage installs the wheels with a pinned
uv, and the runtime stage is `python:3.14-slim` with `ffmpeg` and `libgomp1` for ONNX
Runtime.

```bash
docker build -t yaemiko .
docker run --env-file .env -e ENV=True yaemiko
```

### Local host or VPS

```bash
sudo apt-get update && sudo apt-get upgrade -y          # 1. Update the system
sudo apt-get install -y ffmpeg libgomp1                 # 2. Install ffmpeg, OpenMP
curl -LsSf https://astral.sh/uv/install.sh | sh         # 3. Install uv

git clone https://github.com/bisug/YaeMiko-V2.git  # 4. Clone the repository
cd YaeMiko-V2

uv sync                                                 # 5. Create venv & install dependencies
vi .env                                                 # 6. Add the required keys, see below

uv run python -m Mikobot                                # 7. Start the bot
```

Keep it running with a process supervisor or tmux:

```bash
sudo apt install -y tmux
tmux new -s yaemiko
uv run python -m Mikobot
# detach with Ctrl+b then d, reattach with tmux attach -t yaemiko
```

---

## Continuous integration

[`ci.yml`](.github/workflows/ci.yml) runs on every push to `main` and every pull request. It has
three jobs: `lint`, `test` and `docker`.

The `lint` job syncs the lockfile, checks that installed pins match the manifest, validates JSON
manifests, compiles sources, runs `ruff format --check .` and `ruff check .`, checks whitespace, and
scans for committed bot tokens. The `test` job runs `pytest -v` against a PostgreSQL 18 service.
The `docker` job builds the worker image with Buildx, loads it locally, and asserts its `CMD` is
`python -m Mikobot`.

The test suite in [`tests/`](tests/) covers deployment manifests, documentation links, core
utilities, database operations, security policies, and plugin configurations.

Reproduce the gate locally (with a reachable PostgreSQL instance for the database tests):

```bash
uv sync --frozen
uv run python -m json.tool app.json >/dev/null
uv run python -m json.tool railway.json >/dev/null
uv run python -m compileall -q .
uv run pytest -v
uv run ruff check . && uv run ruff format --check .
git diff --check
```

---

## Security notes

- **Token redaction.** `RedactingFormatter` in [`Mikobot/__init__.py`](Mikobot/__init__.py) rewrites
  anything matching `bot<digits>:<token>` to `bot<redacted>` in every log record.
- **HTTP logger noise.** The `httpx` and `httpcore` loggers are set to `WARNING` because at `INFO`
  they print the complete Telegram API URL, which contains the bot token in the path.
- **Config precedence.** With `ENV` set, environment values win over `.env`; without `ENV`,
  `variables.py` supplies the defaults and also reads the environment.
- **Connection hygiene.** The SQL engine uses `pool_recycle=1800` and optional `pool_pre_ping`
  (off by default; enable with `DB_PRE_PING=True`) to replace connections dropped by managed
  platforms.
- **Docker hygiene.** The runtime stage copies only the virtual environment from the builder, and
  apt lists are removed in both stages.
- **Static analysis.** CodeQL runs on push, on pull requests, and weekly.

---

## Contributing

1. [Open an issue](https://github.com/bisug/YaeMiko-V2/issues) describing the behaviour first.
2. Fork the repository and create a branch from `main`.
3. Follow the layout of the module you are editing: a new feature belongs in
   `Mikobot/plugins/<name>.py` and is picked up automatically.
4. Run the CI gate locally before pushing.
5. Open a pull request that explains the change and references the issue.

For new plugins, set `__mod_name__` so the module appears correctly in `/help`, and give every inline
button an explicit `style`.

Meaningful changes are recorded in [CHANGELOG.md](CHANGELOG.md).

---

## Credits

### Upstream projects

- [Infamous-Hydra](https://github.com/Infamous-Hydra) for the original architecture and maintenance.
  This repository, [bisug/YaeMiko-V2](https://github.com/bisug/YaeMiko-V2), is the maintained fork
  and the main home of the project.
- [Team ProjectCodeX](https://github.com/Team-ProjectCodeX) for the module framework
- [Paul Son Of Lars](https://github.com/PaulSonOfLars) for the original Telegram bot foundation
- [lostb053](https://github.com/lostb053) for the anime module lineage

### Runtime libraries

- [Kurigram](https://github.com/KurimuzonAkuma/Kurigram) for the MTProto client
- [kuricrypt](https://pypi.org/project/kuricrypt/) for accelerated encryption
- [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy) and
  [psycopg](https://github.com/psycopg/psycopg) for the PostgreSQL layer
- [httpx](https://github.com/encode/httpx) for the shared asynchronous HTTP client

### External data sources

- [Openverse](https://openverse.org/) for openly licensed image search
- [Hacker News Algolia API](https://hn.algolia.com/api) for technology news search
- [DuckDuckGo Instant Answer API](https://duckduckgo.com/duckduckgo-help-pages/results/duckduckgo-instant-answer-api)
  for quick web answers
- [TheSportsDB](https://www.thesportsdb.com/) for cricket and football schedules
- [PokeAPI](https://pokeapi.co/) for Pokemon reference data

### Services

- [Heroku](https://www.heroku.com/) for worker hosting; PostgreSQL provisioned separately
- [Render](https://render.com/) and [Railway](https://railway.app/) for one-click container deploys
- [GitHub Actions](https://github.com/features/actions),
  [CodeQL](https://github.com/github/codeql) and
  [Dependabot](https://docs.github.com/en/code-security/dependabot) for CI and security

Anyone missing from this list can open a pull request or
[email the maintainers](mailto:makandu2054@gmail.com). The bot name, username and ID are fetched
from Telegram at startup rather than hardcoded.

---

## License

[MIT](LICENSE) with copyright held by Infamous-Hydra and ProjectCodeX. See the
[LICENSE](LICENSE) file for the full text.
