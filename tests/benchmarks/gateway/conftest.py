"""Run the hold benchmark's tests on SQLite and on PostgreSQL, with nothing but the local database reachable."""

from __future__ import annotations

import socket
from typing import Any

import pytest
from benchmarks.gateway.stores import Ledger, postgres_ledger, sqlite_ledger

from tests.gateway.accounting.conftest import postgres_url  # noqa: F401 -- the PostgreSQL server fixture

LOCAL = {"127.0.0.1", "::1", "localhost"}


@pytest.fixture(autouse=True)
def local_only(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Fail any connection beyond this machine: the database may be local, every vendor is the fake one."""
    attempts: list[Any] = []
    connect, lookup = socket.socket.connect, socket.getaddrinfo

    def guarded_connect(self: socket.socket, address: Any) -> Any:
        if isinstance(address, tuple) and address[0] not in LOCAL:
            attempts.append(address)
            raise AssertionError(f"the benchmark tried the network: {address!r}")
        return connect(self, address)

    def guarded_lookup(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host not in LOCAL:
            attempts.append(host)
            raise AssertionError(f"the benchmark looked up a host: {host!r}")
        return lookup(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_lookup)
    return attempts


@pytest.fixture(params=["sqlite", "postgres"])
def ledger(request: pytest.FixtureRequest) -> Ledger:
    """Fresh ledgers on one store: each call opens an empty one."""
    if request.param == "sqlite":
        return sqlite_ledger
    return postgres_ledger(request.getfixturevalue("postgres_url"))
