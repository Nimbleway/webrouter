"""Requests that need no SQL read are answered while slow key lookups hold every lookup thread.

That holds while the version check is due too. Callers with the same cold key share one lookup, and new
lookups beyond the cap are refused at once.
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

import pytest
from sqlalchemy import Engine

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
    set_off,
)
from web_router_gateway.auth.middleware import MAX_PENDING_LOOKUPS

HELD = 64  # more than any default thread pool, so a shared pool would be full too


def _hold(monkeypatch: pytest.MonkeyPatch, read: str = "load", timeout: float = 10) -> threading.Event:
    """Every call of ``records.<read>`` now waits for the returned gate; the default holds key-row reads only."""
    gate, real = threading.Event(), getattr(records, read)

    def slow(*args: Any) -> Any:
        gate.wait(timeout=timeout)
        return real(*args)

    monkeypatch.setattr(records, read, slow)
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
    gate = _hold(monkeypatch)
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
    gate = _hold(monkeypatch)
    cold = _cold(middleware, HELD)
    await asyncio.sleep(0.05)
    clock.now += 1  # the version check is due
    started = time.monotonic()
    try:
        sent = await asyncio.wait_for(_call(middleware, headers=[bearer(warm.token)]), timeout=2)
        waited = time.monotonic() - started
    finally:
        gate.set()
    assert sent[0]["status"] == 200 and waited < 0.5  # well under the one-second wait for the check
    await asyncio.gather(*cold)


async def test_cold_lookups_beyond_the_cap_are_refused_at_once(
    engine: Engine, data_auth: Authenticator, monkeypatch: pytest.MonkeyPatch
) -> None:
    middleware = KeyAuthMiddleware(App(), data_auth)
    warm = await _warm(middleware, engine)
    gate = _hold(monkeypatch)
    gone = _cold(middleware, MAX_PENDING_LOOKUPS)
    await asyncio.sleep(0.05)
    try:
        over, cached = await asyncio.wait_for(
            asyncio.gather(*_cold(middleware, 1), _call(middleware, headers=[bearer(warm.token)])), timeout=2
        )
    finally:
        gate.set()
    assert over[0]["status"] == 503 and (b"retry-after", b"1") in over[0]["headers"]
    assert cached[0]["status"] == 200
    assert all(sent[0]["status"] == 401 for sent in await asyncio.gather(*gone))
    assert (await _cold(middleware, 1)[0])[0]["status"] == 401  # the drained queue takes lookups again


async def test_parallel_calls_with_one_cold_key_share_one_lookup(
    engine: Engine, data_auth: Authenticator, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    middleware = KeyAuthMiddleware(App(), data_auth)
    key = create_virtual_key(engine, team="t")
    gate = _hold(monkeypatch)
    calls = [asyncio.create_task(_call(middleware, headers=[bearer(key.token)])) for _ in range(100)]
    await asyncio.sleep(0.05)
    calls[0].cancel()  # the caller that started the lookup leaves; the others still get its answer
    gate.set()
    sent = await asyncio.wait_for(asyncio.gather(*calls[1:]), timeout=2)
    assert [s[0]["status"] for s in sent] == [200] * 99
    set_off(engine, Plane.DATA, key.kid, off=True)
    clock.now += 1  # the version check clears the cache, so the next call reads the key again
    assert (await _call(middleware, headers=[bearer(key.token)]))[0]["status"] == 401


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
    calls[0].cancel()  # a caller that leaves does not stop the check the others wait on
    gate.set()
    assert all(sent[0]["status"] == 200 for sent in await asyncio.gather(*calls[1:]))
    assert len(runs) == 1
