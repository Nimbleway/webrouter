"""Admission: key then team permits before provider work; only admitted calls reach the provider."""

from __future__ import annotations

import asyncio

import pytest

from tests.gateway.limits.conftest import Provider, admission, principal
from web_router_gateway.config.schema_limits import Limit
from web_router_gateway.limits import Admission, LimitError, LocalPermitStore, Permit, Scope
from web_router_gateway.limits.admission import _release

TEAM = Scope("team", "research")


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
    assert store.in_flight(Scope("key", "kid000000002")) == 0
    assert provider.calls == 1
    provider.gate.set()
    await first
    assert store._counters == {}


async def test_a_team_refusal_refunds_the_key_rate(store: LocalPermitStore, provider: Provider) -> None:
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


async def test_a_waiting_call_cancelled_holds_nothing(store: LocalPermitStore, provider: Provider) -> None:
    gate = admission(store, team=Limit(max_concurrency=1), wait=10)
    provider.gate.clear()
    first = asyncio.create_task(_call(gate, provider))
    waiting = asyncio.create_task(_call(gate, provider, "kid000000002"))
    await asyncio.sleep(0.01)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    provider.gate.set()
    await first
    assert provider.calls == 1
    assert store._counters == {}


async def test_every_permit_goes_back_even_when_one_fails() -> None:
    returned: list[str] = []

    def permit(name: str, fails: bool = False) -> Permit:
        async def give_back(refund: bool) -> None:
            returned.append(name)
            if fails:
                raise OSError("store unreachable")

        return Permit(Scope("key", name), give_back)

    with pytest.raises(OSError):
        await _release([permit("a"), permit("b", fails=True), permit("c")])
    assert returned == ["c", "b", "a"]
