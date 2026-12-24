"""A pool the Gateway builds itself from ``gateway.yaml``, over the fake vendor, reached over REST or MCP.

``vendor-a`` is tried first and ``vendor-b`` next. The library's order over a credential set lists only the vendors it
ships, so :func:`served` names these two in its place; the router, its time limits included, is built as in production.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from tests.gateway.api.conftest import Rig, config, dns, rig, vendor
from tests.gateway.isolation.accounts import CHAIN, keys
from tests.gateway.mcp.conftest import call
from web_router_gateway.providers import gateway_pool, routers
from web_router_gateway.storage.models import attempt_events, budget_reservations, spend_events

__all__ = ["dns", "rig", "vendor"]

ARGUMENTS: dict[str, dict[str, Any]] = {
    "search": {"query": "q"},
    "extract": {"urls": ["https://docs.example/a"]},
    "answer": {"query": "q"},
}
LIMIT = 0.2
"""Each method's vendor limit in these tests, in seconds."""


@dataclass(frozen=True)
class Reply:
    """One call's end: the vendor that answered, or the error's code, and how long the caller waited."""

    provider: str | None
    code: str | None
    seconds: float


@dataclass(frozen=True)
class Served:
    """One Gateway and its client."""

    rig: Rig
    client: httpx.AsyncClient

    async def send(self, plane: str, method: str) -> Reply:
        started = time.monotonic()
        if plane == "rest":
            body = (await self.client.post(f"/v1/{method}", json=ARGUMENTS[method])).json()
        else:
            result = await call(self.client, method, ARGUMENTS[method])
            answered = {"provider": result["_meta"].get("webrouter/provider")} if not result["isError"] else {}
            body = answered or json.loads(result["content"][0]["text"])
        return Reply(body.get("provider"), body.get("error", {}).get("code"), time.monotonic() - started)

    def attempts(self) -> list[tuple[str, str, str | None]]:
        """Every recorded attempt, as ``(provider, outcome, error class)``."""
        columns = (attempt_events.c.provider, attempt_events.c.outcome, attempt_events.c.error_class)
        with self.rig.engine.connect() as connection:
            return sorted(tuple(row) for row in connection.execute(select(*columns)))  # type: ignore[misc]

    def charged(self) -> int:
        """Every settled charge, in micro-dollars; asserts no hold is still open."""
        with self.rig.engine.connect() as connection:
            states = set(connection.execute(select(budget_reservations.c.state)).scalars())
            amounts = select(spend_events.c.amount_micros).where(spend_events.c.kind == "settle")
            total = sum(connection.execute(amounts).scalars())
        assert "held" not in states, states
        return total


Serve = Callable[..., AbstractAsyncContextManager[Served]]


@pytest.fixture
def served(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> Iterator[Serve]:
    """``served(timeouts, vendors=CHAIN, grants=...)``: a Gateway over the ``vendors`` its credential set holds."""
    pools = []

    @asynccontextmanager
    async def serve(
        timeouts: dict[str, Any], *, vendors: tuple[str, ...] = CHAIN, policy: Any = None, **options: Any
    ) -> AsyncIterator[Served]:
        order = {"search": list(vendors), "extract": list(vendors), "browser": []}
        monkeypatch.setattr(routers, "keyed_chains", lambda _, methods: {method: order[method] for method in methods})
        gateway = config(
            credentials=[{"id": one, "vendor": one, "values": {"api_key": f"env:KEY_{one[-1]}"}} for one in vendors],
            credential_sets=[{"id": "shared", "members": list(vendors)}],
            timeouts=timeouts,
            **({"policy": policy} if policy else {}),
        )
        pool = gateway_pool(gateway, {f"KEY_{name[-1]}": key for name, key in keys("shared", 1).items()})
        pools.append(pool)
        async with rig.client(rig.app(gateway, pool=pool, **options)) as client:
            yield Served(rig, client)

    yield serve
    for pool in pools:
        pool.close()


def limits(call_seconds: float = 30, seconds: float = LIMIT) -> dict[str, Any]:
    """A ``timeouts`` section giving each method's vendors ``seconds``, and the whole call ``call_seconds``."""
    return {"vendor_seconds": dict.fromkeys(ARGUMENTS, seconds), "call_seconds": call_seconds}
