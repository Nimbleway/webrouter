"""Usage counts every hold a paid call was charged for once, and none that was given back unsent."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.execution.conftest import TEAM, WIDE, Rig, new_id, search
from tests.gateway.execution.test_retry_claims import crashed

from web_router_gateway.requests import ClaimError
from web_router_gateway.storage.models import budget_windows
from web_router_gateway.storage.models.usage import UNRECORDED
from web_router_gateway.usage.reads import usage_of
from web_router_gateway.usage.rollup import roll_up

Row = tuple[str | None, str | None, int, int, int]
"""Provider, outcome, charges, spent and assumed charges."""


def usage(rig: Rig, team: str, batch: int = 100) -> list[Row]:
    with rig.engine.connect() as connection:
        while roll_up(connection, batch):
            pass
        rows = usage_of(connection, team, date.min, date.max)
    return [(row.provider, row.outcome, row.charges, row.spent_micros, row.assumed_charges) for row in rows]


@pytest.mark.parametrize("batch", [1, 100])
async def test_a_fallback_counts_each_hold_once_and_a_refused_retry_nothing(
    rig: Rig, vendor: FakeVendor, batch: int
) -> None:
    vendor.script("vendor-a", "search", Step.fail(503))
    vendor.script("vendor-b", "search", Step.ok(0.002))
    executor = rig.executor()
    await executor.run(WIDE, search("call"), request_id=new_id(), retry_key="retry")
    with pytest.raises(ClaimError):
        await executor.run(WIDE, search("call"), request_id=new_id(), retry_key="retry")

    counted = usage(rig, TEAM, batch)

    assert sorted(counted, key=str) == [("vendor-b", "answered", 1, 2000, 0), (None, "failed", 1, 1000, 0)]
    assert usage(rig, UNRECORDED) == []
    with rig.engine.connect() as connection:
        assert connection.execute(select(budget_windows.c.spent_micros)).scalars().all() == [3000]


async def test_a_crashed_calls_assumed_charge_leaves_usage_when_its_retry_takes_it_back(
    rig: Rig, vendor: FakeVendor
) -> None:
    executor, _ = crashed(rig, "retry", recovered=True)
    assert usage(rig, UNRECORDED) == [(None, None, 1, 0, 1)]
    vendor.script("vendor-a", "search", Step.ok(0.001))
    await executor.run(WIDE, search("call"), request_id=new_id(), retry_key="retry")

    assert usage(rig, TEAM) == [("vendor-a", "answered", 1, 1000, 0)]
    assert usage(rig, UNRECORDED) == [(None, None, 1, 0, 0)]
