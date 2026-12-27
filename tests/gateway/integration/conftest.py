"""Paid calls end to end over the real executor, router pool, claim store and budget ledger, on SQLite and PostgreSQL.

Every test runs once per store. SQLite is a WAL file the Gateway opens itself; PostgreSQL is a database of its own
on the server the Gateway suites share (:mod:`tests.gateway.postgres`), skipped when there is none.
Two credential sets, ``s1`` and ``s2``, each hold made-up keys for ``vendor-a`` and ``vendor-b``, booked by the fake
vendor under ``s1@v1`` and ``s2@v1``. ``NARROW`` runs on ``s1`` and may reach only ``vendor-a``; ``WIDE`` runs on
``s2`` and may reach both. Nothing reaches a network except the loopback a PostgreSQL server listens on.
"""

from __future__ import annotations

import socket
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pytest
from sqlalchemy import Engine

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.execution.conftest import NARROW, WIDE, config, prices
from tests.gateway.isolation.accounts import ALIASES, CHAIN, FIRST, async_router
from tests.gateway.isolation.gateway_adapter import GatewayPool
from tests.gateway.storage.conftest import Target, postgres_database, target
from web_router import AsyncWebRouter
from web_router.vendors.catalog import get_catalog
from web_router_gateway.execution import Executor, Grant
from web_router_gateway.requests import ClaimStore, RequestDigester
from web_router_gateway.storage.store import Store, open_store

__all__ = ["NARROW", "WIDE", "postgres_database", "target"]

MASTER = b"test-master-key-integration"
GRANTS = {NARROW.kid: Grant("s1", providers=frozenset({"vendor-a"})), WIDE.kid: Grant("s2")}
LOOPBACK = ("127.0.0.1", "::1", "localhost")


@dataclass
class Rig:
    """One store and one pool over both credential sets, with executors built over them."""

    target: Target
    store: Store
    gateway: GatewayPool[AsyncWebRouter]

    @property
    def engine(self) -> Engine:
        return self.store.engine

    def executor(self, *, clock: datetime | None = None, grants: Mapping[str, Grant] = GRANTS) -> Executor:
        """An executor whose claims read ``clock`` (now when ``None``), granting each key id what ``grants`` says."""
        now = None if clock is None else (lambda: clock)
        claims = ClaimStore(self.engine, RequestDigester((MASTER,)), now=now)
        return Executor(
            config(),
            self.gateway.pool,
            self.engine,
            claims,
            grants=lambda key: grants[key.kid],
            prices=prices,
        )


@pytest.fixture(autouse=True)
def loopback_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any connect beyond loopback: the fake vendor must never open a socket."""
    connect = socket.socket.connect

    def guarded(self: socket.socket, address: Any) -> Any:
        if self.family == socket.AF_UNIX or address[0] in LOOPBACK:
            return connect(self, address)
        raise AssertionError(f"a test tried the network: {address!r}")

    monkeypatch.setattr(socket.socket, "connect", guarded)


@pytest.fixture
def vendor() -> Iterator[FakeVendor]:
    fake = FakeVendor(ALIASES)
    with fake.installed(*CHAIN, methods=["search"]):
        yield fake


@pytest.fixture
def rig(vendor: FakeVendor, target: Target) -> Iterator[Rig]:
    get_catalog()  # loaded once here: concurrent first calls would each read it, past a test's wait
    store = open_store(target.config, migrate_schema=True, environ=target.environ)
    built = Rig(target, store, GatewayPool(FIRST, async_router))
    try:
        yield built
    finally:
        built.gateway.pool.close()
        built.store.close()
