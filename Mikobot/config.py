"""Application configuration loaded from process environment and .env."""

from __future__ import annotations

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
            value = value.strip().strip("\"'")
            if key and key not in os.environ:
                os.environ[key] = value
    except FileNotFoundError:
        pass


# Load .env before importing Mikobot.logger so LOG_LEVEL and LOG_FORMAT apply.
_load_local_env()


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


def _default_workers() -> int:
    cpu = os.process_cpu_count() or os.cpu_count() or 1
    return min(32, max(2, cpu * 2))


WORKERS = env_int("WORKERS", _default_workers())

API_ID = env_int("API_ID", message="Your API_ID env variable is not a valid integer.")
API_HASH = os.environ.get("API_HASH", None)
ALLOW_CHATS = env_bool("ALLOW_CHATS", default=True)
ALLOW_EXCL = env_bool("ALLOW_EXCL")
DB_URI = os.environ.get("DATABASE_URL")
DEL_CMDS = env_bool("DEL_CMDS")
BAN_STICKER = os.environ.get("BAN_STICKER", "")
EVENT_LOGS = _env_int_or_raw("EVENT_LOGS")
INFOPIC = env_bool("INFOPIC", True)
MESSAGE_DUMP = _env_int_or_raw("MESSAGE_DUMP")
LOAD = os.environ.get("LOAD", "").split()
NO_LOAD = os.environ.get("NO_LOAD", "").split()
STRICT_GBAN = env_bool("STRICT_GBAN", True)
ACTIVITY_LOG = env_bool("ACTIVITY_LOG", True)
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
DEV_USERS = _int_set(
    os.environ.get("DEV_USERS", "").split(),
    "Your dev users list does not contain valid integers.",
)
SUDO_USERS = _int_set(
    os.environ.get("SUDO_USERS", "").split(),
    "Your sudo users list does not contain valid integers.",
)
MOD_USERS = _int_set(
    os.environ.get("MOD_USERS", "").split(),
    "Your mod users list does not contain valid integers.",
)

SUDO_USERS.add(OWNER_ID)
DEV_USERS.add(OWNER_ID)

# Sudo includes devs; owner is already present in both sets.
SUDO_USERS = list(SUDO_USERS) + list(DEV_USERS)
DEV_USERS = list(DEV_USERS)
MOD_USERS = list(MOD_USERS)
SUPPORT_STAFF = list({OWNER_ID, *SUDO_USERS, *DEV_USERS, *MOD_USERS})
