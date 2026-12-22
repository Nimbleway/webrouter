"""One Gateway deployment, run in process over the fake vendor: no keys, no network, no MCP.

It runs once on a SQLite file and once on PostgreSQL (when a server is set). The operator migrates and mints the
first admin key with ``webrouter-gateway`` itself, as on a fresh host. Both listeners' apps then serve over that
store. A restart closes the store and the router pool and builds every app, cache and pool again over the same
store. DNS is stubbed and the vendor lives in memory (:mod:`tests.fixtures.fake_provider`); its first backend bills
``CHARGE_USD`` a call.
"""

from __future__ import annotations

import socket
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.admin.conftest import Cli, cli, postgres_database, target
from tests.gateway.api.conftest import METHODS, SET, Rig, dns, vendor
from tests.gateway.isolation.accounts import CHAIN, async_router, keys
from tests.gateway.isolation.gateway_adapter import GatewayPool
from web_router_gateway.admin.app import build_admin_app
from web_router_gateway.auth import KeyCache
from web_router_gateway.config import GatewayConfig
from web_router_gateway.storage.url import database_url

__all__ = ["cli", "dns", "postgres_database", "target", "vendor"]

CONFIG_DOC: dict[str, Any] = {"teams": [{"id": "default"}]}  # the team named keys are made in
CONFIG = GatewayConfig.model_validate(CONFIG_DOC)
CHARGE_USD = 0.001
CALLS_PER_METHOD = 4
REAL_LOOKUP = socket.getaddrinfo
BODIES: dict[str, dict[str, Any]] = {
    "search": {"query": "webrouter"},
    "extract": {"urls": ["https://docs.example/page"]},
    "answer": {"query": "what is webrouter?"},
}


class Deployment:
    """The store and router pool of one running Gateway, and clients for its two listeners."""

    def __init__(self, cli: Cli) -> None:
        self.cli = cli
        self._open()

    def _open(self) -> None:
        self.store = self.cli.store()
        self.pool = GatewayPool({SET: keys(SET, 1)}, async_router).pool

    def close(self) -> None:
        self.pool.close()
        self.store.close()

    def restart(self) -> None:
        self.close()
        self._open()

    def data(self, token: str, *, config: GatewayConfig = CONFIG, peer: str = "127.0.0.1") -> httpx.AsyncClient:
        """A client of the data app as ``config`` builds it, connecting from ``peer``."""
        app = Rig(self.store.engine, self.pool, token).app(config)
        transport = httpx.ASGITransport(app=app, client=(peer, 50000))
        headers = {"Authorization": f"Bearer {token}"}
        return httpx.AsyncClient(transport=transport, base_url="http://gateway", headers=headers)

    def admin(self, token: str) -> httpx.AsyncClient:
        app = build_admin_app(self.store.engine, KeyCache(self.store.engine))
        auth = {"Authorization": f"Bearer {token}"}
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://admin", headers=auth)


@pytest.fixture
def owner(cli: Cli) -> str:
    """The first admin key, minted by ``webrouter-gateway admin bootstrap`` on the migrated store."""
    code, out, _ = cli("admin", "bootstrap")
    assert code == 0
    return out.strip()


@pytest.fixture
def lookups(dns: list[str], cli: Cli, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stubbed lookups for vendors, with the test database's own host still resolved for real."""
    stubbed, store = socket.getaddrinfo, database_url(cli.target.config, cli.target.environ).host

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        return (REAL_LOOKUP if host == store else stubbed)(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


@pytest.fixture
def gateway(owner: str, cli: Cli, vendor: FakeVendor, lookups: None) -> Iterator[Deployment]:
    for method in METHODS:
        vendor.script(CHAIN[0], method, *[Step.ok(CHARGE_USD)] * CALLS_PER_METHOD)
    deployment = Deployment(cli)
    try:
        yield deployment
    finally:
        deployment.close()
