"""The paid-call pipeline over a real router pool, budget ledger and claim store, with the fake vendor behind it.

One credential set, ``shared``, holds a made-up key for ``vendor-a`` and ``vendor-b``; both keys book under the
alias ``shared``. Two keys share it: ``narrow`` may reach only ``vendor-a``, ``wide`` both. Each test runs on SQLite
and on PostgreSQL, and can close the store and open it again as a restarted process would.
"""

from __future__ import annotations

import socket
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import Engine, make_url
from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.isolation.accounts import CHAIN, async_router, keys
from tests.gateway.isolation.gateway_adapter import GatewayPool
from tests.gateway.storage.conftest import DATABASE_VARIABLE, Target, postgres_database, postgres_url, target

from web_router import AsyncWebRouter
from web_router.routing import PriceSnapshot
from web_router.routing.price_snapshot import PriceKey
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.config import GatewayConfig
from web_router_gateway.execution import Call, Executor, Grant
from web_router_gateway.providers import RouterPool
from web_router_gateway.requests import ClaimStore, RequestDigester
from web_router_gateway.storage.store import Store, open_store

__all__ = ["postgres_database", "postgres_url", "target"]

SET = "shared"
KEYS = keys(SET, 1)
PRICES: dict[PriceKey, float] = {("search", "vendor-a", None): 0.001, ("search", "vendor-b", None): 0.002}
"""``vendor-a`` is the cheaper, so it is tried first with or without a cost cap."""
MASTER = b"test-master-key-execution"
TEAM = "research"

NARROW = Principal(Plane.DATA, "kidnarrow001", TEAM, None, None, frozenset())
WIDE = Principal(Plane.DATA, "kidwide00001", TEAM, None, None, frozenset())
GRANTS = {NARROW.kid: Grant(SET, providers=frozenset({"vendor-a"})), WIDE.kid: Grant(SET)}


def prices() -> PriceSnapshot:
    return PriceSnapshot(version="test-prices-1", overrides=PRICES)


def search(subject: str, provider: str = "auto") -> Call:
    return Call("search", {"query": subject}, provider)


def new_id() -> str:
    return uuid.uuid4().hex


def config(**overrides: Any) -> GatewayConfig:
    """A Gateway with team ``research``; ``overrides`` replace top-level sections."""
    return GatewayConfig.model_validate({"teams": [{"id": TEAM}], **overrides})


@dataclass
class Rig:
    """Everything a test drives: the store, the pool, the claims and a way to build an executor over them."""

    target: Target
    store: Store
    pool: RouterPool[AsyncWebRouter, Any]

    @property
    def engine(self) -> Engine:
        return self.store.engine

    def claims(self) -> ClaimStore:
        return ClaimStore(self.engine, RequestDigester((MASTER,)))

    def executor(self, gateway: GatewayConfig | None = None, **options: Any) -> Executor:
        options.setdefault("grants", lambda principal: GRANTS[principal.kid])
        options.setdefault("prices", prices)
        return Executor(gateway or config(), self.pool, self.engine, self.claims(), **options)

    def reopen(self) -> Store:
        """Close the store and open it again, as a restarted process does."""
        self.store.close()
        self.store = open_store(self.target.config, environ=self.target.environ)
        return self.store


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch, target: Target) -> None:
    """Fail the test on any connect or DNS lookup, except the PostgreSQL database the store runs on."""
    allowed = make_url(target.environ[DATABASE_VARIABLE]).host if target.environ else None
    connect, lookup = socket.socket.connect, socket.getaddrinfo

    def guard(real: Any, host_of: Any) -> Any:
        def checked(*args: Any, **kwargs: Any) -> Any:
            if allowed is None or host_of(args) != allowed:
                raise AssertionError(f"the fake vendor tried the network: {args!r}")
            return real(*args, **kwargs)

        return checked

    monkeypatch.setattr(socket.socket, "connect", guard(connect, lambda args: args[1][0]))
    monkeypatch.setattr(socket, "getaddrinfo", guard(lookup, lambda args: args[0]))


@pytest.fixture
def vendor() -> Iterator[FakeVendor]:
    fake = FakeVendor({key: SET for key in KEYS.values()})
    with fake.installed(*CHAIN, methods=["search"]):
        yield fake


@pytest.fixture
def rig(vendor: FakeVendor, target: Target) -> Iterator[Rig]:
    store = open_store(target.config, migrate_schema=True, environ=target.environ)
    built = Rig(target, store, GatewayPool({SET: KEYS}, async_router).pool)
    try:
        yield built
    finally:
        built.pool.close()
        built.store.close()
