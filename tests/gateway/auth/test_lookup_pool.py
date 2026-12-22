"""Requests that need no SQL read are answered while slow key lookups hold every lookup thread.

That holds while the version check is due too, and cold lookups beyond the cap are refused at once.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest
from sqlalchemy import Connection, Engine

from tests.gateway.auth.conftest import Clock, bearer
from tests.gateway.auth.test_middleware import App, _call
from web_router_gateway.auth import (
    Authenticator,
    KeyAuthMiddleware,
    NewKey,
    Plane,
    create_virtual_key,
    generate,
    records,
)
from web_router_gateway.auth.middleware import LOOKUP_WORKERS, MAX_PENDING_LOOKUPS

HELD = 64  # more than any default thread pool, so a shared pool would be full too


def _hold_lookups(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """Every key-row read now waits for the returned gate; the version check still reads at once."""
    gate = threading.Event()
    real = records.load

    def slow(connection: Connection, plane: Plane, kid: str) -> Any:
        gate.wait(timeout=10)
        return real(connection, plane, kid)

    monkeypatch.setattr(records, "load", slow)
    return gate


def _cold(middleware: KeyAuthMiddleware, count: int) -> list[asyncio.Task[list[dict[str, Any]]]]:
    return [asyncio.create_task(_call(middleware, headers=[bearer(generate(Plane.DATA).token)])) for _ in range(count)]


async def _warm(middleware: KeyAuthMiddleware, engine: Engine) -> NewKey:
    key = create_virtual_key(engine, team="t")
    assert (await _call(middleware, headers=[bearer(key.token)]))[0]["status"] == 200
    return key


@pytest.mark.parametrize("held", [0, HELD])
async def test_cached_and_malformed_keys_skip_the_queue(
    engine: Engine, data_auth: Authenticator, monkeypatch: pytest.MonkeyPatch, held: int
) -> None:
    middleware = KeyAuthMiddleware(App(), data_auth)
    warm = await _warm(middleware, engine)
    gate = _hold_lookups(monkeypatch)
    cold = _cold(middleware, held)
    await asyncio.sleep(0.05)  # let the cold lookups take their threads
    try:
        fast = await asyncio.wait_for(
            asyncio.gather(_call(middleware, headers=[bearer(warm.token)]), _call(middleware, headers=["Bearer x"])),
            timeout=2,
        )
        await asyncio.wait_for(asyncio.to_thread(lambda: None), timeout=2)  # the app's own thread work still runs
    finally:
        gate.set()
    assert [sent[0]["status"] for sent in fast] == [200, 401]
    assert all(sent[0]["status"] == 401 for sent in await asyncio.gather(*cold))


async def test_a_cached_key_skips_the_queue_when_the_version_check_is_due(
    engine: Engine, data_auth: Authenticator, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    middleware = KeyAuthMiddleware(App(), data_auth)
    warm = await _warm(middleware, engine)
    gate = _hold_lookups(monkeypatch)
    cold = _cold(middleware, HELD)
    await asyncio.sleep(0.05)
    clock.now += 1  # the version check is due
    try:
        sent = await asyncio.wait_for(_call(middleware, headers=[bearer(warm.token)]), timeout=2)
    finally:
        gate.set()
    assert sent[0]["status"] == 200
    await asyncio.gather(*cold)


async def test_cold_lookups_beyond_the_cap_are_refused_at_once(
    engine: Engine, data_auth: Authenticator, monkeypatch: pytest.MonkeyPatch
) -> None:
    middleware = KeyAuthMiddleware(App(), data_auth)
    warm = await _warm(middleware, engine)
    gate = _hold_lookups(monkeypatch)
    gone = _cold(middleware, MAX_PENDING_LOOKUPS)
    await asyncio.sleep(0.05)
    try:
        over, cached = await asyncio.wait_for(
            asyncio.gather(*_cold(middleware, 1), _call(middleware, headers=[bearer(warm.token)])), timeout=2
        )
        for task in gone:
            task.cancel()  # the queued lookups are dropped; the running ones keep their threads, and their slots
        await asyncio.gather(*gone, return_exceptions=True)
        cold = _cold(middleware, MAX_PENDING_LOOKUPS - LOOKUP_WORKERS)
        await asyncio.sleep(0.05)
        still_over = await asyncio.wait_for(_cold(middleware, 1)[0], timeout=2)
    finally:
        gate.set()
    assert over[0]["status"] == 503 and (b"retry-after", b"1") in over[0]["headers"]
    assert cached[0]["status"] == 200 and still_over[0]["status"] == 503
    assert all(sent[0]["status"] == 401 for sent in await asyncio.gather(*cold))
    assert (await _cold(middleware, 1)[0])[0]["status"] == 401  # the drained queue takes lookups again


async def test_callers_that_find_the_version_check_due_share_one_run(
    engine: Engine, data_auth: Authenticator, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    middleware = KeyAuthMiddleware(App(), data_auth)
    warm = await _warm(middleware, engine)
    gate, runs, real = threading.Event(), [], data_auth.check_version

    def slow() -> None:
        runs.append(1)
        gate.wait(timeout=10)
        real()

    monkeypatch.setattr(data_auth, "check_version", slow)
    clock.now += 1
    calls = [asyncio.create_task(_call(middleware, headers=[bearer(warm.token)])) for _ in range(5)]
    await asyncio.sleep(0.05)
    gate.set()
    assert all(sent[0]["status"] == 200 for sent in await asyncio.gather(*calls))
    assert len(runs) == 1
