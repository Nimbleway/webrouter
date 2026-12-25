"""Which calls run on the team's routing profile: auto in any spelling, and never a call that names its backend."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.execution.conftest import SET, WIDE, Rig, new_id, search

from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant
from web_router_gateway.storage.models import budget_reservations


async def test_a_named_backend_runs_while_the_teams_profile_is_refused(rig: Rig, vendor: FakeVendor) -> None:
    executor = rig.executor(grants=lambda _: Grant(SET, profile="ranked", unrunnable=frozenset({"ranked"})))

    served = await executor.run(WIDE, search("call", provider="vendor-b"), request_id=new_id())
    with pytest.raises(ExecutionError) as refused:
        await executor.run(WIDE, search("call"), request_id=new_id())

    with pytest.raises(ExecutionError) as racing:  # max is refused for every key, before any routing
        await executor.run(WIDE, search("call", provider="max"), request_id=new_id())

    assert served.response.provider == "vendor-b"
    assert refused.value.code is ExecutionCode.ROUTING_UNAVAILABLE
    assert racing.value.code is ExecutionCode.VENDOR_NOT_ALLOWED
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-b"]


@pytest.mark.parametrize("provider", ["AUTO", "search:auto"])
async def test_auto_in_any_spelling_is_held_and_routed_as_auto(rig: Rig, vendor: FakeVendor, provider: str) -> None:
    executor = rig.executor()
    routed = await executor.run(WIDE, search("call"), request_id=(first := new_id()))
    spelled = await executor.run(WIDE, search("call", provider=provider), request_id=(second := new_id()))

    held = _held(rig)
    assert spelled.response.provider == routed.response.provider and held[second] == held[first] > 0


def _held(rig: Rig) -> dict[str, int]:
    columns = (budget_reservations.c.id, budget_reservations.c.amount_micros)
    with rig.engine.connect() as connection, connection.begin():
        return {row.id: row.amount_micros for row in connection.execute(select(*columns))}
