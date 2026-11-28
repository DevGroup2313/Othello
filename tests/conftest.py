from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from othello.db import Database, migrate
from othello.settings import ensure_presets

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def database(tmp_path) -> Database:
    return Database(tmp_path / "test.sqlite3")


@pytest.fixture
def db(database):
    conn = database.connect()
    migrate(conn)
    ensure_presets(conn)
    yield conn
    conn.close()


@pytest.fixture
def admin(db) -> dict:
    db.execute(
        "INSERT INTO users (username, display_name, password_hash, role, created_at)"
        " VALUES ('ada', 'Ada', 'x', 'admin', '2026-01-01T00:00:00Z')"
    )
    return dict(db.execute("SELECT * FROM users WHERE username = 'ada'").fetchone())


@pytest.fixture
def profile(db):
    from othello.settings import default_profile
    return default_profile(db)


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def mock_client_factory(handler):
    """A client_factory for collect() that routes requests to `handler` but keeps the offline guard."""
    from othello.netguard import make_client

    def factory(*, offline: bool, timeout: float = 30.0):
        return make_client(offline=offline, timeout=timeout, transport=httpx.MockTransport(handler))

    return factory
