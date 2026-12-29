"""A cached caller waits about a second at most for a slow version check, then its unexpired entry answers."""

from __future__ import annotations

import asyncio
import time

import pytest
from sqlalchemy import Connection, Engine

from tests.gateway.auth.conftest import Clock, bearer
from tests.gateway.auth.test_lookup_pool import HELD, _cold, _hold, _warm
from tests.gateway.auth.test_middleware import App, _call
from web_router_gateway.auth import Authenticator, KeyAuthMiddleware, Plane, records, set_off


@pytest.mark.parametrize("held", [0, HELD])
async def test_a_cached_caller_waits_a_second_at_most_for_the_version_check(
    engine: Engine, data_auth: Authenticator, clock: Clock, monkeypatch: pytest.MonkeyPatch, held: int
) -> None:
    middleware = KeyAuthMiddleware(App(), data_auth)
    warm = await _warm(middleware, engine)
    lookups, version = _hold(monkeypatch), _hold(monkeypatch, "config_version", timeout=3)
    cold = _cold(middleware, held)
    await asyncio.sleep(0.05)
    clock.now += 1  # the version check is due, and its read is held
    started = time.monotonic()
    try:
        sent = await asyncio.wait_for(_call(middleware, headers=[bearer(warm.token)]), timeout=2)
        waited = time.monotonic() - started
    finally:
        lookups.set()
        version.set()
    assert sent[0]["status"] == 200 and waited < 1.5
    await asyncio.gather(*cold)


async def test_a_cached_caller_is_answered_after_a_check_that_ran_past_its_interval(
    engine: Engine, data_auth: Authenticator, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    middleware = KeyAuthMiddleware(App(), data_auth)
    warm = await _warm(middleware, engine)
    lookups, real = _hold(monkeypatch), records.config_version

    def slow(connection: Connection) -> int:
        clock.now += 1  # the read outlasts the interval, so the check is due again when it returns
        return real(connection)

    monkeypatch.setattr(records, "config_version", slow)
    cold = _cold(middleware, HELD)
    await asyncio.sleep(0.05)
    clock.now += 1
    try:
        sent = await asyncio.wait_for(_call(middleware, headers=[bearer(warm.token)]), timeout=2)
    finally:
        lookups.set()
    assert sent[0]["status"] == 200
    await asyncio.gather(*cold)


async def test_a_key_disabled_during_a_slow_check_is_refused_once_it_completes(
    engine: Engine, data_auth: Authenticator, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    middleware = KeyAuthMiddleware(App(), data_auth)
    warm = await _warm(middleware, engine)
    version = _hold(monkeypatch, "config_version", timeout=3)
    clock.now += 1
    assert (await _call(middleware, headers=[bearer(warm.token)]))[0]["status"] == 200  # from its entry
    set_off(engine, Plane.DATA, warm.kid, off=True)
    version.set()
    clock.now += 1
    assert (await _call(middleware, headers=[bearer(warm.token)]))[0]["status"] == 401
