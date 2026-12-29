"""The in-memory permit store: boundaries, waiting, timeout, cancellation and release-once."""

from __future__ import annotations

import asyncio

import pytest

from tests.gateway.limits.conftest import Clock, in_flight, take
from web_router_gateway.config.schema_limits import Limit
from web_router_gateway.limits import LimitCode, LimitError, LocalPermitStore, Scope

KEY = Scope("key", "kid000000001")
ONE_AT_A_TIME = Limit(max_concurrency=1)


async def test_concurrency_cap_refuses_the_call_over_it(store: LocalPermitStore) -> None:
    limit = Limit(max_concurrency=2)
    first = await store.acquire(KEY, limit, 0)
    await store.acquire(KEY, limit, 0)
    with pytest.raises(LimitError) as refused:
        await store.acquire(KEY, limit, 0)
    assert (refused.value.code, refused.value.status, refused.value.retry_after) == (
        LimitCode.CONCURRENCY_LIMITED,
        429,
        1,
    )
    assert refused.value.details == {"scope": "key", "retry_after": 1}
    assert LimitError(LimitCode.RATE_LIMITED, "key", 0).retry_after == 1  # never "retry now"
    store.release(first)
    await store.acquire(KEY, limit, 0)
    assert in_flight(store, KEY) == 2


async def test_many_callers_at_once_get_exactly_the_cap(store: LocalPermitStore) -> None:
    results = await asyncio.gather(
        *(store.acquire(KEY, Limit(max_concurrency=5), 0) for _ in range(50)), return_exceptions=True
    )
    assert sum(not isinstance(result, LimitError) for result in results) == 5
    assert in_flight(store, KEY) == 5


async def test_rpm_refuses_until_the_oldest_start_leaves_the_window(store: LocalPermitStore, clock: Clock) -> None:
    limit = Limit(rpm=3)
    for _ in range(3):
        store.release(await take(store, KEY, limit))  # giving a permit back does not refund the rate
        clock.now += 10
    clock.now += 0.5  # 29.5 s left: a client told 29 would retry before the window frees
    with pytest.raises(LimitError) as refused:
        await take(store, KEY, limit)
    assert (refused.value.code, refused.value.retry_after) == (LimitCode.RATE_LIMITED, 30)
    clock.now += 29.5
    await take(store, KEY, limit)


async def test_a_refused_call_does_not_use_up_the_rate(store: LocalPermitStore, clock: Clock) -> None:
    limit = Limit(rpm=1)
    await take(store, KEY, limit)
    clock.now += 59
    with pytest.raises(LimitError):
        await take(store, KEY, limit)
    clock.now += 1
    await take(store, KEY, limit)


async def test_a_waiting_caller_gets_the_slot_given_back(store: LocalPermitStore) -> None:
    held = await store.acquire(KEY, ONE_AT_A_TIME, 0)
    waiting = asyncio.create_task(store.acquire(KEY, ONE_AT_A_TIME, 5))
    await asyncio.sleep(0.01)
    assert not waiting.done()
    store.release(held)
    granted = await asyncio.wait_for(waiting, 1)
    assert in_flight(store, KEY) == 1
    store.release(granted)
    assert in_flight(store, KEY) == 0


async def test_two_slots_back_at_once_wake_a_waiter_once(store: LocalPermitStore) -> None:
    limit = Limit(max_concurrency=2)
    held = [await store.acquire(KEY, limit, 0), await store.acquire(KEY, limit, 0)]
    waiting = asyncio.create_task(store.acquire(KEY, limit, 5))
    await asyncio.sleep(0.01)
    for permit in held:  # back to back, before the waiter runs again
        store.release(permit)
    await asyncio.wait_for(waiting, 1)
    assert in_flight(store, KEY) == 1


async def test_a_wait_that_times_out_is_refused_and_counts_nothing(store: LocalPermitStore) -> None:
    await store.acquire(KEY, ONE_AT_A_TIME, 0)
    with pytest.raises(LimitError) as refused:
        await store.acquire(KEY, ONE_AT_A_TIME, 0.05)
    assert refused.value.code is LimitCode.CONCURRENCY_LIMITED
    assert in_flight(store, KEY) == 1


async def test_a_cancelled_waiter_holds_nothing(store: LocalPermitStore) -> None:
    held = await store.acquire(KEY, ONE_AT_A_TIME, 0)
    waiting = asyncio.create_task(store.acquire(KEY, ONE_AT_A_TIME, 10))
    await asyncio.sleep(0.01)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    store.release(held)
    assert in_flight(store, KEY) == 0
    await store.acquire(KEY, ONE_AT_A_TIME, 0)


async def test_a_permit_goes_back_once_however_often_it_is_released(store: LocalPermitStore) -> None:
    permit = await store.acquire(KEY, ONE_AT_A_TIME, 0)
    store.release(permit)
    store.release(permit)
    await store.acquire(KEY, ONE_AT_A_TIME, 0)
    with pytest.raises(LimitError):
        await store.acquire(KEY, ONE_AT_A_TIME, 0)


async def test_scopes_are_counted_apart(store: LocalPermitStore) -> None:
    await store.acquire(KEY, ONE_AT_A_TIME, 0)
    await store.acquire(Scope("team", KEY.name), ONE_AT_A_TIME, 0)
    await store.acquire(Scope("key", "kid000000002"), ONE_AT_A_TIME, 0)


async def test_idle_scopes_are_forgotten(store: LocalPermitStore, clock: Clock) -> None:
    store.release(await take(store, KEY, ONE_AT_A_TIME))
    assert store._counters == {}
    store.release(await take(store, KEY, Limit(rpm=5)))
    assert set(store._counters) == {KEY.id}  # its start is still in the rate window
    clock.now += 60
    store.release(await take(store, KEY, ONE_AT_A_TIME))
    assert store._counters == {}


async def test_expired_scopes_nobody_touches_again_are_swept(store: LocalPermitStore, clock: Clock) -> None:
    async def touch(name: str, limit: Limit) -> None:
        store.release(await take(store, Scope("key", name), limit))

    clock.now += 10
    await touch("a", Limit(rpm=5))  # starts at 1010
    clock.now += 50
    await touch("b", ONE_AT_A_TIME)  # a window since the store began: sweeps, "a" not yet expired
    assert set(store._counters) == {"key:a"}
    clock.now += 10
    await touch("c", ONE_AT_A_TIME)  # "a" has expired, but the next sweep is a window away
    assert set(store._counters) == {"key:a"}
    clock.now += 50
    await touch("c", ONE_AT_A_TIME)
    assert store._counters == {}


async def test_a_waiter_cancelled_right_after_its_wake_leaves_nothing(store: LocalPermitStore) -> None:
    held = await store.acquire(KEY, ONE_AT_A_TIME, 0)
    waiting = asyncio.create_task(store.acquire(KEY, ONE_AT_A_TIME, 10))
    await asyncio.sleep(0.01)
    store.release(held)  # wakes the waiter, which has not run yet
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert store._counters == {}
