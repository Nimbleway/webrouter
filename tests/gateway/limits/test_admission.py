"""Admission: key then team permits before provider work; only admitted calls reach the provider."""

from __future__ import annotations

import asyncio

import pytest

from tests.gateway.limits.conftest import Provider, admission, in_flight, principal, take
from web_router_gateway.config.schema_limits import Limit
from web_router_gateway.limits import Admission, LimitCode, LimitError, LocalPermitStore, Scope

TEAM = Scope("team", "research")
KEY = Scope("key", "kid000000001")
ONE = Limit(max_concurrency=1)


async def _call(gate: Admission, provider: Provider, kid: str = "kid000000001") -> None:
    async with gate.admit(principal(kid)):
        await provider()


async def test_only_admitted_calls_reach_the_provider(store: LocalPermitStore, provider: Provider) -> None:
    gate = admission(store, key=Limit(max_concurrency=2))
    provider.gate.clear()
    calls = [asyncio.create_task(_call(gate, provider)) for _ in range(10)]
    await asyncio.sleep(0.01)
    assert (provider.calls, provider.running) == (2, 2)
    provider.gate.set()
    results = await asyncio.gather(*calls, return_exceptions=True)
    assert sum(isinstance(result, LimitError) for result in results) == 8
    assert (provider.calls, provider.peak) == (2, 2)
    assert store._counters == {}  # every permit came back


async def test_a_team_refusal_gives_back_the_key_permit(store: LocalPermitStore, provider: Provider) -> None:
    gate = admission(store, key=Limit(max_concurrency=5), team=Limit(max_concurrency=1))
    provider.gate.clear()
    first = asyncio.create_task(_call(gate, provider, "kid000000001"))
    await asyncio.sleep(0.01)
    with pytest.raises(LimitError) as refused:
        await _call(gate, provider, "kid000000002")
    assert refused.value.kind == "team"
    assert in_flight(store, Scope("key", "kid000000002")) == 0
    assert provider.calls == 1
    provider.gate.set()
    await first
    assert store._counters == {}


async def test_a_team_refusal_leaves_the_key_rate_unused(store: LocalPermitStore, provider: Provider) -> None:
    gate = admission(store, key=Limit(rpm=1), team=Limit(max_concurrency=1))
    provider.gate.clear()
    busy = asyncio.create_task(_call(gate, provider, "kid000000001"))
    await asyncio.sleep(0.01)
    for _ in range(3):
        with pytest.raises(LimitError) as refused:
            await _call(gate, provider, "kid000000002")
        assert refused.value.kind == "team"
    provider.gate.set()
    await busy
    await _call(gate, provider, "kid000000002")  # its rate was never used
    assert provider.calls == 2


async def test_a_team_limit_replaces_the_default(store: LocalPermitStore, provider: Provider) -> None:
    gate = admission(store, team=Limit(max_concurrency=10), research=Limit(max_concurrency=1))
    async with gate.admit(principal()) as permits:
        assert [permit.scope for permit in permits] == [TEAM]
        with pytest.raises(LimitError):
            await _call(gate, provider, "kid000000002")


async def test_open_limits_take_no_permit(store: LocalPermitStore, provider: Provider) -> None:
    gate = admission(store, key=Limit(rpm=5), team=Limit(max_concurrency=1))
    async with gate.admit(principal(team=None)) as permits:
        assert [permit.scope.kind for permit in permits] == ["key"]
    async with admission(store).admit(principal()) as permits:
        assert permits == ()


async def test_a_failed_or_cancelled_call_gives_its_permits_back(store: LocalPermitStore, provider: Provider) -> None:
    gate = admission(store, key=Limit(max_concurrency=1), team=Limit(max_concurrency=1))
    with pytest.raises(RuntimeError):
        async with gate.admit(principal()):
            raise RuntimeError("provider failed")
    provider.gate.clear()
    running = asyncio.create_task(_call(gate, provider))
    await asyncio.sleep(0.01)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert store._counters == {}


async def test_a_call_cancelled_while_waiting_for_its_team_gives_the_key_slot_back(
    store: LocalPermitStore, provider: Provider
) -> None:
    gate = admission(store, key=ONE, team=ONE, wait=10)
    await store.acquire(TEAM, ONE, 0)  # a busy call holds the team's only slot
    waiting = asyncio.create_task(_call(gate, provider, "kid000000002"))
    await asyncio.sleep(0.01)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert in_flight(store, Scope("key", "kid000000002")) == 0
    assert in_flight(store, TEAM) == 1  # the busy call still holds its own


async def test_one_wait_covers_the_key_and_the_team(store: LocalPermitStore, provider: Provider) -> None:
    gate = admission(store, key=ONE, team=ONE, wait=0.2)
    key, _ = await store.acquire(KEY, ONE, 0), await store.acquire(TEAM, ONE, 0)
    loop = asyncio.get_running_loop()
    loop.call_later(0.15, store.release, key)  # the key comes free near the end of the wait
    began = loop.time()
    with pytest.raises(LimitError) as refused:
        await _call(gate, provider)
    assert refused.value.kind == "team"
    assert loop.time() - began < 0.3  # not a fresh wait for the team after the key's


async def test_a_team_over_its_rate_is_refused_before_waiting_for_the_key(
    store: LocalPermitStore, provider: Provider
) -> None:
    gate = admission(store, key=ONE, team=Limit(rpm=1), wait=1)
    store.release(await take(store, TEAM, Limit(rpm=1)))
    await store.acquire(KEY, ONE, 0)  # the key's slot is busy
    with pytest.raises(LimitError) as refused:
        await asyncio.wait_for(_call(gate, provider), 0.5)
    assert (refused.value.code, refused.value.kind, refused.value.retry_after) == (LimitCode.RATE_LIMITED, "team", 60)
