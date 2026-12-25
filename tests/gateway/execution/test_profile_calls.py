"""A team whose routing profile cannot run: only a call that names its backend still runs."""

from __future__ import annotations

import pytest
from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.execution.conftest import SET, WIDE, Rig, new_id, search

from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant


async def test_a_named_backend_runs_while_the_teams_profile_is_refused(rig: Rig, vendor: FakeVendor) -> None:
    executor = rig.executor(grants=lambda _: Grant(SET, profile="ranked", routing_refused=True))

    served = await executor.run(WIDE, search("call", provider="vendor-b"), request_id=new_id())
    with pytest.raises(ExecutionError) as refused:
        await executor.run(WIDE, search("call"), request_id=new_id())

    with pytest.raises(ExecutionError) as racing:  # max is refused for every key, before any routing
        await executor.run(WIDE, search("call", provider="max"), request_id=new_id())

    assert served.response.provider == "vendor-b"
    assert refused.value.code is ExecutionCode.ROUTING_UNAVAILABLE
    assert racing.value.code is ExecutionCode.VENDOR_NOT_ALLOWED
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-b"]
