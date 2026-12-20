"""The in-memory permit store: boundaries, waiting, timeout, cancellation and release-once."""

from __future__ import annotations

import asyncio

import pytest

from tests.gateway.limits.conftest import Clock, in_flight
from web_router_gateway.config.schema_limits import Limit
from web_router_gateway.limits import LimitCode, LimitError, LocalPermitStore, Permit, Scope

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
    await first.release()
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
        await (await store.acquire(KEY, limit, 0)).release()  # giving a permit back does not refund the rate
        clock.now += 10
    with pytest.raises(LimitError) as refused:
        await store.acquire(KEY, limit, 0)
    assert (refused.value.code, refused.value.retry_after) == (LimitCode.RATE_LIMITED, 30)
    clock.now += 30
    await store.acquire(KEY, limit, 0)


async def test_a_refused_call_does_not_use_up_the_rate(store: LocalPermitStore, clock: Clock) -> None:
    limit = Limit(rpm=1)
    await store.acquire(KEY, limit, 0)
    clock.now += 59
    with pytest.raises(LimitError):
        await store.acquire(KEY, limit, 0)
    clock.now += 1
    await store.acquire(KEY, limit, 0)


async def test_a_waiting_caller_gets_the_slot_given_back(store: LocalPermitStore) -> None:
    held = await store.acquire(KEY, ONE_AT_A_TIME, 0)
    waiting = asyncio.create_task(store.acquire(KEY, ONE_AT_A_TIME, 5))
    await asyncio.sleep(0.01)
    assert not waiting.done()
    await held.release()
    granted = await asyncio.wait_for(waiting, 1)
    assert in_flight(store, KEY) == 1
    await granted.release()
    assert in_flight(store, KEY) == 0


async def test_two_slots_back_at_once_wake_a_waiter_once(store: LocalPermitStore) -> None:
    limit = Limit(max_concurrency=2)
    held = [await store.acquire(KEY, limit, 0), await store.acquire(KEY, limit, 0)]
    waiting = asyncio.create_task(store.acquire(KEY, limit, 5))
    await asyncio.sleep(0.01)
    for permit in held:  # back to back, before the waiter runs again
        await permit.release()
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
    await held.release()
    assert in_flight(store, KEY) == 0
    await store.acquire(KEY, ONE_AT_A_TIME, 0)


async def test_a_permit_goes_back_once_however_often_it_is_released(store: LocalPermitStore) -> None:
    permit = await store.acquire(KEY, ONE_AT_A_TIME, 0)
    await permit.release()
    await permit.release()
    await store.acquire(KEY, ONE_AT_A_TIME, 0)
    with pytest.raises(LimitError):
        await store.acquire(KEY, ONE_AT_A_TIME, 0)


async def test_scopes_are_counted_apart(store: LocalPermitStore) -> None:
    await store.acquire(KEY, ONE_AT_A_TIME, 0)
    await store.acquire(Scope("team", KEY.name), ONE_AT_A_TIME, 0)
    await store.acquire(Scope("key", "kid000000002"), ONE_AT_A_TIME, 0)


async def test_idle_scopes_are_forgotten(store: LocalPermitStore, clock: Clock) -> None:
    await (await store.acquire(KEY, ONE_AT_A_TIME, 0)).release()
    assert store._counters == {}
    await (await store.acquire(KEY, Limit(rpm=5), 0)).release()
    assert set(store._counters) == {KEY.id}  # its start is still in the rate window
    clock.now += 60
    await (await store.acquire(KEY, ONE_AT_A_TIME, 0)).release()
    assert store._counters == {}


async def test_expired_scopes_nobody_touches_again_are_swept(store: LocalPermitStore, clock: Clock) -> None:
    async def touch(name: str, limit: Limit) -> None:
        await (await store.acquire(Scope("key", name), limit, 0)).release()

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
    await held.release()  # wakes the waiter, which has not run yet
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert store._counters == {}


async def test_a_refund_takes_the_start_out_of_the_rate(store: LocalPermitStore, clock: Clock) -> None:
    limit = Limit(rpm=2)
    kept = await store.acquire(KEY, limit, 0)
    clock.now += 1
    await (await store.acquire(KEY, limit, 0)).refund()
    await kept.release()
    await store.acquire(KEY, limit, 0)  # the refunded start left a place in the window
    with pytest.raises(LimitError) as refused:
        await store.acquire(KEY, limit, 0)
    assert refused.value.retry_after == 59  # the kept start, a second older, is still the oldest


async def test_permit_goes_back_to_the_store_once() -> None:
    calls: list[bool] = []

    async def give_back(refund: bool) -> None:
        calls.append(refund)

    permit = Permit(KEY, give_back)
    await permit.release()
    await permit.release()
    await permit.refund()
    assert calls == [False]
    refunded = Permit(KEY, give_back)
    await refunded.refund()
    await refunded.release()
    assert calls == [False, True]
