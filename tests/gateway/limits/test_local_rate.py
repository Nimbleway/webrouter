"""The in-memory permit store checks each rate before a caller waits, and again when its call starts."""

from __future__ import annotations

import asyncio

import pytest

from tests.gateway.limits.conftest import take
from web_router_gateway.config.schema_limits import Limit
from web_router_gateway.limits import LimitCode, LimitError, LocalPermitStore, Permit, Scope

KEY = Scope("key", "kid000000001")
TEAM = Scope("team", "research")


async def test_a_call_over_the_rate_is_refused_before_it_waits(store: LocalPermitStore) -> None:
    limit = Limit(max_concurrency=1, rpm=1)
    store.check([(KEY, limit)])  # nothing counted yet
    await take(store, KEY, limit)
    with pytest.raises(LimitError) as refused:
        store.check([(TEAM, Limit(rpm=5)), (KEY, limit)])
    assert (refused.value.code, refused.value.kind) == (LimitCode.RATE_LIMITED, "key")


async def test_a_start_counts_in_every_rate_or_in_none(store: LocalPermitStore) -> None:
    await take(store, TEAM, Limit(rpm=1))
    key = await store.acquire(KEY, Limit(rpm=1), 0)
    team = await store.acquire(TEAM, Limit(rpm=1), 0)
    with pytest.raises(LimitError) as refused:
        store.start([key, team])
    assert refused.value.kind == "team"
    store.release(key)
    await take(store, KEY, Limit(rpm=1))  # the refused start left the key's rate untouched


async def test_a_rate_that_filled_during_the_wait_refuses_the_waiting_call(store: LocalPermitStore) -> None:
    limit = Limit(max_concurrency=1, rpm=2)
    first = await take(store, KEY, limit)
    waiting = asyncio.create_task(take(store, KEY, limit, 5))
    await asyncio.sleep(0)
    store.release(first)
    store.release(await take(store, KEY, limit))  # takes the freed slot, and the last start, first
    with pytest.raises(LimitError) as refused:
        await waiting
    assert refused.value.code is LimitCode.RATE_LIMITED


@pytest.mark.parametrize("cap", [1, 3])  # slots freed one at a time, then three at once
async def test_waiters_never_start_more_calls_than_the_rate(store: LocalPermitStore, cap: int) -> None:
    limit = Limit(max_concurrency=cap, rpm=cap + 1)
    held = [await take(store, KEY, limit) for _ in range(cap)]
    waiting = [asyncio.create_task(take(store, KEY, limit, 1)) for _ in range(6)]
    await asyncio.sleep(0)
    started, seen = cap, set[asyncio.Task[Permit]]()
    while held:
        for permit in held:
            store.release(permit)
        await asyncio.sleep(0)
        new = [task for task in waiting if task.done() and task not in seen]
        seen.update(new)
        held = [task.result() for task in new if task.exception() is None]
        started += len(held)
    await asyncio.gather(*waiting, return_exceptions=True)
    assert started == limit.rpm
    refused = [task.exception() for task in waiting if task.exception() is not None]
    assert len(refused) == 6 - (limit.rpm - cap)
    assert all(isinstance(exc, LimitError) and exc.code is LimitCode.RATE_LIMITED for exc in refused)
