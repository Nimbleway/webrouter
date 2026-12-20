"""The REST data plane over a real store, key cache, router pool and claim store, with the fake vendor behind it.

One credential set, ``shared``, holds a made-up key for ``vendor-a`` and ``vendor-b``, which serve search, extract
and answer. Requests go through the whole ASGI app, key middleware included, over an in-process HTTP client. DNS is
stubbed: every name resolves to a public address except :data:`PRIVATE_NAME`, so no test touches the network.
"""

from __future__ import annotations

import socket
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.isolation.accounts import CHAIN, async_router, keys
from tests.gateway.isolation.gateway_adapter import GatewayPool
from tests.gateway.storage.conftest import sqlite_target
from web_router import AsyncWebRouter
from web_router.routing import PriceSnapshot
from web_router.routing.price_snapshot import PriceKey
from web_router_gateway.api import build_data_app
from web_router_gateway.auth import KeyCache, create_virtual_key
from web_router_gateway.config import GatewayConfig
from web_router_gateway.execution import Grant
from web_router_gateway.providers import RouterPool
from web_router_gateway.requests import ClaimStore, RequestDigester
from web_router_gateway.storage.store import open_store

SET = "shared"
TEAM = "research"
MASTER = b"test-master-key-rest-api"
METHODS = ("search", "extract", "answer")
PRICES: dict[PriceKey, float] = {
    (method, name, None): cost for method in METHODS for name, cost in zip(CHAIN, (0.001, 0.002), strict=True)
}
PUBLIC_IP = "93.184.215.14"
PRIVATE_NAME = "intranet.example"


def prices() -> PriceSnapshot:
    return PriceSnapshot(version="test-prices-rest", overrides=PRICES)


def config(**overrides: Any) -> GatewayConfig:
    """A Gateway with team ``research``; ``overrides`` replace top-level sections."""
    return GatewayConfig.model_validate({"teams": [{"id": TEAM}], **overrides})


def team_budget(limit_usd: float) -> dict[str, object]:
    return {"teams": [{"id": TEAM, "budgets": [{"limit_usd": limit_usd, "period": "day"}]}]}


@dataclass
class Rig:
    """The store, pool and claims, and a way to build the app and a client for it."""

    engine: Engine
    pool: RouterPool[AsyncWebRouter, Any]
    token: str

    def claims(self) -> ClaimStore:
        return ClaimStore(self.engine, RequestDigester((MASTER,)))

    def app(self, gateway: GatewayConfig | None = None, *, engine: Engine | None = None, **options: Any) -> Any:
        options.setdefault("grants", lambda _: Grant(SET))
        options.setdefault("held", lambda _: frozenset(CHAIN))
        options.setdefault("prices", prices)
        target = engine or self.engine
        claims = ClaimStore(target, RequestDigester((MASTER,)))
        return build_data_app(gateway or config(), self.pool, target, claims, KeyCache(self.engine), **options)

    def client(self, app: Any, token: str | None = None) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {token or self.token}"}
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gateway", headers=headers)


@pytest.fixture
def vendor() -> Iterator[FakeVendor]:
    fake = FakeVendor({key: SET for key in keys(SET, 1).values()})
    with fake.installed(*CHAIN, methods=list(METHODS)):
        yield fake


@pytest.fixture
def dns(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stubbed lookups; returns the names asked. :data:`PRIVATE_NAME` resolves to a private address."""
    asked: list[str] = []

    def getaddrinfo(host: str, port: object, *_: object, **__: object) -> list[tuple[Any, ...]]:
        asked.append(host)
        address = "10.0.0.5" if host == PRIVATE_NAME else PUBLIC_IP
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port or 0))]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return asked


@pytest.fixture
def rig(vendor: FakeVendor, dns: list[str], tmp_path: Path) -> Iterator[Rig]:
    store = open_store(sqlite_target(tmp_path / "data").config, migrate_schema=True)
    pool = GatewayPool({SET: keys(SET, 1)}, async_router).pool
    try:
        yield Rig(store.engine, pool, create_virtual_key(store.engine, team=TEAM).token)
    finally:
        pool.close()
        store.close()


@pytest.fixture
async def client(rig: Rig) -> AsyncIterator[httpx.AsyncClient]:
    async with rig.client(rig.app()) as built:
        yield built
