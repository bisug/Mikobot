"""Application configuration loaded from process environment and .env."""

from __future__ import annotations

import json
import os
from pathlib import Path


def _load_local_env():
    env_file = Path(__file__).resolve().parent.parent / ".env"
    try:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip("\\\"'")
            if key and key not in os.environ:
                os.environ[key] = value
    except FileNotFoundError:
        pass


# Load .env before importing Mikobot.logger so LOG_LEVEL and LOG_FORMAT apply.
_load_local_env()

from Mikobot.logger import LOGGER  # noqa: E402


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean")


def env_int(name, default=None, message=None):
    """Read an integer from the environment with a message a user can act on.

    os.environ.get(name, None) returns None when unset, and int(None) raises
    TypeError, which an `except ValueError` around it would never catch. Catch
    both so a missing or malformed variable reports the same helpful error.
    """
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        if default is not None:
            return default
        raise SystemExit(message or f"Your {name} environment variable is not set.")
    try:
        return int(str(raw).strip())
    except ValueError:
        raise SystemExit(
            message or f"Your {name} environment variable is not a valid integer."
        ) from None


def _env_int_or_raw(name):
    raw = os.environ.get(name, None)
    if raw and str(raw).strip().lstrip("-").isdigit():
        return int(str(raw).strip())
    return raw


def _int_set(values, message):
    try:
        return {int(x) for x in values}
    except ValueError:
        raise Exception(message) from None


def _load_elevated_users():
    path = Path(__file__).resolve().parent / "elevated_users.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        LOGGER.exception("Unable to load elevated users from %s", path)
        return {}


WORKERS = env_int("WORKERS", min(8, (os.cpu_count() or 4) * 2))

API_ID = env_int("API_ID", message="Your API_ID env variable is not a valid integer.")
API_HASH = os.environ.get("API_HASH", None)
ALLOW_CHATS = env_bool("ALLOW_CHATS", default=True)
ALLOW_EXCL = env_bool("ALLOW_EXCL")
DB_URI = os.environ.get("DATABASE_URL")
DEL_CMDS = env_bool("DEL_CMDS")
BAN_STICKER = os.environ.get("BAN_STICKER", "")
EVENT_LOGS = _env_int_or_raw("EVENT_LOGS")
INFOPIC = env_bool("INFOPIC", True)
# Rich messages render as "unsupported" in some current Android, Web and Desktop
# clients even though the Bot API accepts them. Off unless every client renders them.
RICH_MESSAGES = env_bool("RICH_MESSAGES")
MESSAGE_DUMP = _env_int_or_raw("MESSAGE_DUMP")
LOAD = os.environ.get("LOAD", "").split()
NO_LOAD = os.environ.get("NO_LOAD", "").split()
STRICT_GBAN = env_bool("STRICT_GBAN", True)
ACTIVITY_LOG = env_bool("ACTIVITY_LOG", False)
SUPPORT_ID = env_int("SUPPORT_ID", -100)  # Support group id
SUPPORT_CHAT = os.environ.get("SUPPORT_CHAT", "Ecstasy_Realm")
TEMP_DOWNLOAD_DIRECTORY = os.environ.get("TEMP_DOWNLOAD_DIRECTORY", "./")
TOKEN = os.environ.get("TOKEN", None)

OWNER_ID = env_int(
    "OWNER_ID", message="Your OWNER_ID env variable is not a valid integer."
)

BL_CHATS = _int_set(
    os.environ.get("BL_CHATS", "").split(),
    "Your blacklisted chats list does not contain valid integers.",
)
DRAGONS = _int_set(
    os.environ.get("DRAGONS", "").split(),
    "Your sudo or dev users list does not contain valid integers.",
)
DEV_USERS = _int_set(
    os.environ.get("DEV_USERS", "").split(),
    "Your sudo or dev users list does not contain valid integers.",
)
DEMONS = _int_set(
    os.environ.get("DEMONS", "").split(),
    "Your support users list does not contain valid integers.",
)
TIGERS = _int_set(
    os.environ.get("TIGERS", "").split(),
    "Your tiger users list does not contain valid integers.",
)
WOLVES = _int_set(
    os.environ.get("WOLVES", "").split(),
    "Your whitelisted users list does not contain valid integers.",
)

ELEVATED_USERS = _load_elevated_users()
DRAGONS.update(int(user_id) for user_id in ELEVATED_USERS.get("sudos", []))
DEMONS.update(int(user_id) for user_id in ELEVATED_USERS.get("supports", []))
WOLVES.update(int(user_id) for user_id in ELEVATED_USERS.get("whitelists", []))
TIGERS.update(int(user_id) for user_id in ELEVATED_USERS.get("tigers", []))
DRAGONS.add(OWNER_ID)
DEV_USERS.add(OWNER_ID)

# Baseline copies of the resolved tiers. These must be taken after the elevated
# users are merged and the owner is added, otherwise apply_elevated_users rebuilds
# the runtime lists from a baseline that is missing the owner and every promoted
# user, silently dropping them on the next promotion.
CONFIG_SUDOS = set(DRAGONS)
CONFIG_DEMONS = set(DEMONS)
CONFIG_WOLVES = set(WOLVES)
CONFIG_TIGERS = set(TIGERS)

SUPPORT_STAFF = (
    [int(OWNER_ID)] + list(DRAGONS) + list(WOLVES) + list(DEMONS) + list(DEV_USERS)
)
DRAGONS = list(DRAGONS) + list(DEV_USERS)
DEV_USERS = list(DEV_USERS)
WOLVES = list(WOLVES)
DEMONS = list(DEMONS)
TIGERS = list(TIGERS)
