"""Browser sessions over the real library, router pool and budget ledger, with Steel's API answered in process."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from tests.gateway.execution.conftest import SET, TEAM, WIDE, Rig, config, new_id
from tests.gateway.isolation.gateway_adapter import GatewayPool
from tests.gateway.mcp.conftest import call
from tests.gateway.storage.conftest import Target, postgres_database, target

from web_router import AsyncWebRouter
from web_router.routing import PriceSnapshot
from web_router_gateway.api import build_data_app
from web_router_gateway.auth import KeyCache, Principal, create_virtual_key
from web_router_gateway.browser import Browsers, Session, constants
from web_router_gateway.execution import Grant
from web_router_gateway.storage.models import budget_reservations, spend_events
from web_router_gateway.storage.store import open_store

__all__ = ["postgres_database", "target"]

Client = Callable[..., httpx.AsyncClient]
TOOLS = [
    "browser_open",
    "browser_goto",
    "browser_snapshot",
    "browser_click",
    "browser_type",
    "browser_press",
    "browser_screenshot",
    "browser_read",
    "browser_close",
]
"""Written out, not read from the library: a tool it drops or renames must fail a test here."""
SECRET = "test-steel-key-0001"
MINUTE_MICROS, FIVE_MINUTES_MICROS, FULL_MICROS = 1667, 8334, 16667
"""One, five and ten minutes on Steel, at its listed $0.00166667 a minute, each total rounded up."""
MAY_BROWSE = Grant(SET, methods=frozenset({"browser"}))


@dataclass
class FakeSteel:
    """Steel's session API: what it was sent, how it answers, and which sessions it still runs."""

    opens: list[dict[str, Any]] = field(default_factory=list)
    running: set[str] = field(default_factory=set)
    open_status: int = 200
    open_error: type[httpx.TransportError] | None = None
    release_status: int = 200
    release_error: type[httpx.TransportError] | None = None
    gate: asyncio.Event | None = None
    """When set, an open and a release wait for it before they answer."""
    releases: int = 0

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["steel-api-key"] == SECRET
        *_, session_id, action = request.url.path.split("/")
        if request.method == "POST" and action == "sessions":
            return await self._open(request)
        if action == "release":
            self.releases += 1
            if self.gate is not None:
                await self.gate.wait()
            if self.release_error is not None:
                raise self.release_error("lost", request=request)
        if action == "release" and self.release_status == 200:
            self.running.discard(session_id)
            return httpx.Response(200, json={"success": True})
        if action == "release":
            return httpx.Response(self.release_status, json={"message": "no"})
        return httpx.Response(200, json={"id": action, "status": "live" if action in self.running else "released"})

    async def _open(self, request: httpx.Request) -> httpx.Response:
        self.opens.append(json.loads(request.content))
        if self.gate is not None:
            await self.gate.wait()
        if self.open_error is not None:
            raise self.open_error("lost", request=request)
        if self.open_status != 200:
            return httpx.Response(self.open_status, json={"message": f"refused {SECRET}"})
        session_id = f"steel-session-{len(self.opens)}"
        self.running.add(session_id)
        viewer = f"https://app.steel.dev/sessions/{session_id}"
        return httpx.Response(200, json={"id": session_id, "sessionViewerUrl": viewer, "debugUrl": f"{viewer}/player"})


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


@dataclass
class Stand:
    """The session table under test, with the store and vendor behind it."""

    rig: Rig
    steel: FakeSteel
    clock: Clock

    def browsers(self, grant: Grant = MAY_BROWSE, **sections: Any) -> tuple[Browsers, Callable[..., Any]]:
        """A table under ``sections`` of gateway.yaml, and ``open(principal)`` on it under ``grant``."""
        gateway = config(**{"browser": {"enabled": True}, **sections})
        executor = self.rig.executor(gateway, prices=PriceSnapshot, grants=lambda _: grant)
        table = Browsers(gateway, executor, self.rig.engine, clock=self.clock)

        async def open_session(principal: Principal = WIDE) -> Session:
            return await table.open(principal, grant, new_id())

        return table, open_session

    def holds(self) -> list[tuple[str, int | None]]:
        """Each hold's state and what it was charged."""
        with self.rig.engine.connect() as connection:
            rows = connection.execute(select(budget_reservations.c.state, budget_reservations.c.actual_micros))
            return [(state, charged) for state, charged in rows]

    def events(self) -> list[Any]:
        with self.rig.engine.connect() as connection:
            return list(connection.execute(select(spend_events)))


@pytest.fixture
def steel() -> FakeSteel:
    return FakeSteel()


@pytest.fixture
def keys() -> dict[str, str]:
    """The vendors the credential set holds, each with its key."""
    return {"steel": SECRET}


@pytest.fixture
def stand(target: Target, monkeypatch: pytest.MonkeyPatch, steel: FakeSteel, keys: dict[str, str]) -> Iterator[Stand]:
    monkeypatch.setattr(constants, "CHECK_SECONDS", 0.01)

    def router(keys: Any) -> AsyncWebRouter:
        backends = {name: {"api_key": key, "transport": httpx.MockTransport(steel)} for name, key in keys.items()}
        return AsyncWebRouter(provider_config=backends, use_environment=False)

    store = open_store(target.config, migrate_schema=True, environ=target.environ)
    pool = GatewayPool({SET: keys}, router).pool
    try:
        yield Stand(Rig(target, store, pool), steel, Clock())
    finally:
        pool.close()
        store.close()


def app_of(stand: Stand, grant: Grant = MAY_BROWSE, *, offered: bool = True, **sections: Any) -> Any:
    """An app whose keys all hold ``grant``, with the browser sessions when ``offered``."""
    table, _ = stand.browsers(grant, **sections)
    engine, claims, cache = stand.rig.engine, stand.rig.claims(), KeyCache(stand.rig.engine)
    browsers = table if offered else None
    return build_data_app(
        table._config, stand.rig.pool, engine, claims, cache, grants=lambda _: grant, browsers=browsers
    )


@pytest.fixture
def gateway(stand: Stand) -> Client:
    """An MCP client with a new key: of the app given, or of one built from ``sections`` of gateway.yaml."""

    def client(app: Any = None, **sections: Any) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {create_virtual_key(stand.rig.engine, team=TEAM).token}"}
        transport = httpx.ASGITransport(app=app or app_of(stand, **sections))
        return httpx.AsyncClient(transport=transport, base_url="http://gateway", headers=headers)

    return client


async def until(done: Callable[[], object]) -> None:
    """Wait for ``done`` to be true; fail when it is not within five seconds."""
    async with asyncio.timeout(5):
        while not done():
            await asyncio.sleep(0.01)


async def ended(session: Session) -> None:
    """Wait for ``session`` to end on its own; fail when it does not."""
    await until(session.task.done)


async def opened(client: httpx.AsyncClient) -> str:
    result = await call(client, "browser_open", {})
    assert result["isError"] is False, result
    return str(result["structuredContent"]["session_id"])
