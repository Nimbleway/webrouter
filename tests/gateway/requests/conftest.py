"""Claim tests run on a migrated store, once on SQLite and once on PostgreSQL (when the server is set)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine

from tests.gateway.auth.conftest import engine
from tests.gateway.storage.conftest import postgres_database, target
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.requests import ClaimError, ClaimStore, RequestDigester, Timing, paid_call

__all__ = ["engine", "postgres_database", "target"]

MASTER = b"test-master-key-one"
LEASE = timedelta(minutes=5)
BODY = {"query": "ACME-ONLY-INPUT", "max_results": 5}
OP = "search"
KEY = "retry-1"


class WallClock:
    """A wall clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = datetime(2026, 1, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


class Provider:
    """A paid backend that counts every call it receives."""

    def __init__(self, status: int = 200) -> None:
        self.calls: list[str] = []
        self.status = status

    async def __call__(self, request_id: str) -> tuple[dict[str, str], int]:
        self.calls.append(request_id)
        return {"answer": "PROVIDER-ONLY-RESPONSE"}, self.status


@pytest.fixture
def clock() -> WallClock:
    return WallClock()


@pytest.fixture
def make_store(engine: Engine, clock: WallClock) -> Callable[..., ClaimStore]:
    """A fresh store object over the same database: what a restarted process would build."""

    def build(*master_keys: bytes) -> ClaimStore:
        return ClaimStore(engine, RequestDigester(master_keys or (MASTER,)), Timing(lease=LEASE), now=clock)

    return build


@pytest.fixture
def store(make_store: Callable[..., ClaimStore]) -> ClaimStore:
    return make_store()


@pytest.fixture
def provider() -> Provider:
    return Provider()


def principal(kid: str = "kidaaaaaaaaa", team: str = "research") -> Principal:
    """A data-plane caller as the key middleware hands it on."""
    return Principal(Plane.DATA, kid, team, None, None, frozenset())


def new_id() -> str:
    return uuid.uuid4().hex


def refused(
    store: ClaimStore, who: Principal | None = None, *, key: str = KEY, body: object = BODY, op: str = OP
) -> ClaimError:
    """The refusal a paid call gets; the provider it would have called counts no call."""
    provider = Provider()
    with pytest.raises(ClaimError) as caught:
        asyncio.run(paid_call(store, who or principal(), op, key, body, new_id(), provider))
    assert provider.calls == []
    return caught.value
