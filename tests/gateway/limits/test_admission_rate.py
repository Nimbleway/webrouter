"""A call counts toward its key's rate only once it starts, after every slot it needs is held."""

from __future__ import annotations

import asyncio

import pytest

from tests.gateway.limits.conftest import Clock, Provider, admission, principal
from web_router_gateway.config.schema_limits import Limit
from web_router_gateway.limits import Admission, LimitCode, LimitError, LocalPermitStore


async def _call(gate: Admission, provider: Provider, kid: str) -> None:
    async with gate.admit(principal(kid)):
        await provider()


async def test_a_call_that_waited_for_its_team_counts_from_its_start(
    store: LocalPermitStore, provider: Provider, clock: Clock
) -> None:
    gate = admission(store, key=Limit(rpm=1), team=Limit(max_concurrency=1), wait=60)
    provider.gate.clear()
    busy = asyncio.create_task(_call(gate, provider, "kid000000009"))  # holds the team's only slot
    await asyncio.sleep(0)
    late = asyncio.create_task(_call(gate, provider, "kid000000001"))  # key granted at 0, waits for the team
    await asyncio.sleep(0)
    clock.now += 59
    provider.gate.set()
    await busy
    await late  # started at 59
    clock.now += 1.5
    with pytest.raises(LimitError) as refused:  # a second start 1.5 s later would be two in one minute
        await _call(gate, provider, "kid000000001")
    assert (refused.value.code, refused.value.kind) == (LimitCode.RATE_LIMITED, "key")
    assert provider.calls == 2


async def test_two_waiting_calls_on_a_one_per_minute_key_start_once(
    store: LocalPermitStore, provider: Provider, clock: Clock
) -> None:
    gate = admission(store, key=Limit(rpm=1), team=Limit(max_concurrency=1), wait=60)
    provider.gate.clear()
    busy = asyncio.create_task(_call(gate, provider, "kid000000009"))
    await asyncio.sleep(0)
    early = asyncio.create_task(_call(gate, provider, "kid000000001"))  # waits for the team, counted nowhere
    await asyncio.sleep(0)
    clock.now += 60.5
    later = asyncio.create_task(_call(gate, provider, "kid000000001"))
    await asyncio.sleep(0)
    provider.gate.set()
    results = await asyncio.gather(busy, early, later, return_exceptions=True)
    refused = [result for result in results if isinstance(result, LimitError)]
    assert [(exc.code, exc.kind) for exc in refused] == [(LimitCode.RATE_LIMITED, "key")]  # waited, then refused
    assert provider.calls == 2
    assert store._counters.keys() <= {"key:kid000000001", "key:kid000000009"}  # only starts of calls that ran
