from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import urlsplit, urlunsplit


def _postgres_test_url() -> str:
    test_url = os.environ.get("TEST_DATABASE_URL")
    if test_url:
        return test_url

    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        env_path = Path(__file__).resolve().parent.parent / ".env"
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())
        db_url = os.environ.get("DATABASE_URL")

    if not db_url:
        raise RuntimeError(
            "TEST_DATABASE_URL or DATABASE_URL (Postgres) is required to run tests."
        )
    if db_url.startswith("sqlite"):
        raise RuntimeError("SQLite is disabled for tests; use a Postgres DATABASE_URL.")

    parts = urlsplit(db_url)
    db_name = (parts.path or "").lstrip("/")
    if db_name.endswith("_test"):
        return db_url
    test_name = f"{db_name or 'mikobot'}_test"
    return urlunsplit(
        (parts.scheme, parts.netloc, f"/{test_name}", parts.query, parts.fragment)
    )


# Configure dummy test environment variables before importing bot
os.environ.setdefault("TOKEN", "0000000000:CIPLACEHOLDERNOTAREALTOKEN")
os.environ.setdefault("BOT_TOKEN", "0000000000:CIPLACEHOLDERNOTAREALTOKEN")
os.environ.setdefault("DB_NAME", "MIKO_DB")
os.environ.setdefault("OWNER_ID", "123456789")
os.environ.setdefault("API_ID", "12345")
os.environ.setdefault("API_HASH", "abcdef0123456789abcdef0123456789")
os.environ.setdefault("SUPPORT_CHAT", "test_support")
os.environ.setdefault("SUPPORT_ID", "-100123456789")
os.environ.setdefault("EVENT_LOGS", "-100123456789")
os.environ.setdefault("MESSAGE_DUMP", "-100123456789")
os.environ["DATABASE_URL"] = _postgres_test_url()

import pytest  # noqa: E402

import Mikobot  # noqa: E402, F401


@pytest.fixture
def mock_client():
    client = AsyncMock()
    client.me = MagicMock()
    client.me.id = 123456789
    client.me.username = "MikobotTestBot"
    return client


@pytest.fixture
def sample_message():
    """A group message with the fields the event registry filters on."""
    message = MagicMock()
    message.chat.type = "supergroup"
    message.chat.id = -1001234567890
    message.from_user.id = 987654321
    message.from_user.is_bot = False
    message.text = "/ping"
    message.command = None
    return message
