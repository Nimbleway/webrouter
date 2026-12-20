"""Auth tests run on a migrated store, once on SQLite and once on PostgreSQL (when the server is set)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError

from tests.gateway.storage.conftest import Target, postgres_database, postgres_url, target
from web_router_gateway.auth import Authenticator, KeyCache, Plane, Principal, records
from web_router_gateway.auth.keys import checksum
from web_router_gateway.storage import open_store

__all__ = ["postgres_database", "postgres_url", "target"]


class Clock:
    """A monotonic clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def principal(kid: str = "kid000000001", team: str | None = "research") -> Principal:
    """A data-plane caller, as authentication would hand it on."""
    return Principal(Plane.DATA, kid, team, None, None, frozenset())


@pytest.fixture
def engine(target: Target) -> Iterator[Engine]:
    store = open_store(target.config, migrate_schema=True, environ=target.environ)
    with store:
        yield store.engine


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def cache(engine: Engine, clock: Clock) -> KeyCache:
    return KeyCache(engine, clock=clock)


@pytest.fixture
def data_auth(cache: KeyCache) -> Authenticator:
    return Authenticator(Plane.DATA, cache)


@pytest.fixture
def admin_auth(cache: KeyCache) -> Authenticator:
    return Authenticator(Plane.ADMIN, cache)


def bearer(token: str) -> str:
    return f"Bearer {token}"


def forge(plane: Plane, kid: str, secret: str) -> str:
    """A key with a correct checksum around any kid and secret, as an attacker could build one."""
    body = f"{plane.value}_{kid}_{secret}"
    return f"{body}_{checksum(body)}"


def later(seconds: float) -> datetime:
    return datetime.fromtimestamp(datetime.now(UTC).timestamp() + seconds, UTC)


def break_sql(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every key-store read now fails the way a lost database connection does."""

    def down(*_args: object) -> None:
        raise OperationalError("SELECT", {}, Exception("connection refused"))

    monkeypatch.setattr(records, "load", down)
    monkeypatch.setattr(records, "config_version", down)
