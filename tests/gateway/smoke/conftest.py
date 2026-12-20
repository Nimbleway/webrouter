"""One Gateway deployment on a SQLite file, run in process over the fake vendor: no keys, no network, no MCP.

The operator migrates and mints the first admin key with ``webrouter-gateway`` itself, as on a fresh host. Both
listeners' apps then serve over that file: the data app behind the probes, the admin app on its own. A restart closes
the store and the router pool and builds every app, cache and pool again over the same file. DNS is stubbed and the
vendor lives in memory (:mod:`tests.fixtures.fake_provider`); its first backend bills ``CHARGE_USD`` a call.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.admin.conftest import Cli, cli
from tests.gateway.api.conftest import METHODS, SET, Rig, dns, vendor
from tests.gateway.isolation.accounts import CHAIN, async_router, keys
from tests.gateway.isolation.gateway_adapter import GatewayPool
from tests.gateway.storage.conftest import sqlite_target
from web_router_gateway.admin.app import build_admin_app
from web_router_gateway.auth import KeyCache
from web_router_gateway.config import GatewayConfig
from web_router_gateway.observability import observability, with_probes

__all__ = ["cli", "dns", "vendor"]

CONFIG = GatewayConfig.model_validate({"teams": [{"id": "default"}]})  # the team named keys are made in
CHARGE_USD = 0.001
CALLS_PER_METHOD = 4
BODIES: dict[str, dict[str, Any]] = {
    "search": {"query": "webrouter"},
    "extract": {"urls": ["https://docs.example/page"]},
    "answer": {"query": "what is webrouter?"},
}


class Deployment:
    """The store, router pool and readiness of one running Gateway, and clients for its two listeners."""

    def __init__(self, cli: Cli) -> None:
        self.cli = cli
        self._open()

    def _open(self) -> None:
        self.store = self.cli.store()
        self.pool = GatewayPool({SET: keys(SET, 1)}, async_router).pool
        self.readiness = observability(CONFIG, self.store.engine).readiness

    def close(self) -> None:
        self.pool.close()
        self.store.close()

    def restart(self) -> None:
        self.close()
        self._open()

    def data(self, token: str) -> httpx.AsyncClient:
        rig = Rig(self.store.engine, self.pool, token)
        return rig.client(with_probes(rig.app(CONFIG), self.readiness))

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
def gateway(owner: str, cli: Cli, vendor: FakeVendor, dns: list[str]) -> Iterator[Deployment]:
    for method in METHODS:
        vendor.script(CHAIN[0], method, *[Step.ok(CHARGE_USD)] * CALLS_PER_METHOD)
    deployment = Deployment(cli)
    try:
        yield deployment
    finally:
        deployment.close()


@pytest.fixture
def target(tmp_path: Path) -> Any:
    """SQLite only: the acceptance run is the single-host path, on a clean machine with no database server."""
    return sqlite_target(tmp_path / "data")
