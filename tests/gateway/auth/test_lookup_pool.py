"""Requests that need no SQL read are answered while slow key lookups hold every lookup thread."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest
from sqlalchemy import Connection, Engine

from tests.gateway.auth.conftest import bearer
from tests.gateway.auth.test_middleware import App, _call
from web_router_gateway.auth import Authenticator, KeyAuthMiddleware, Plane, create_virtual_key, generate, records

HELD = 64  # more than any default thread pool, so a shared pool would be full too


@pytest.mark.parametrize("held", [0, HELD])
async def test_cached_and_malformed_keys_skip_the_queue(
    engine: Engine, data_auth: Authenticator, monkeypatch: pytest.MonkeyPatch, held: int
) -> None:
    middleware = KeyAuthMiddleware(App(), data_auth)
    warm = create_virtual_key(engine, team="t")
    assert (await _call(middleware, headers=[bearer(warm.token)]))[0]["status"] == 200
    gate = threading.Event()
    real = records.load

    def slow(connection: Connection, plane: Plane, kid: str) -> Any:
        gate.wait(timeout=10)
        return real(connection, plane, kid)

    monkeypatch.setattr(records, "load", slow)
    cold = [asyncio.create_task(_call(middleware, headers=[bearer(generate(Plane.DATA).token)])) for _ in range(held)]
    await asyncio.sleep(0.05)  # let the cold lookups take their threads
    try:
        fast = await asyncio.wait_for(
            asyncio.gather(_call(middleware, headers=[bearer(warm.token)]), _call(middleware, headers=["Bearer x"])),
            timeout=2,
        )
    finally:
        gate.set()
    assert [sent[0]["status"] for sent in fast] == [200, 401]
    assert all(sent[0]["status"] == 401 for sent in await asyncio.gather(*cold))
