"""A budget set on a virtual key holds on its paid calls, beside its team's budgets.

``vendor-a`` costs 0.001 a call. The team has a day budget of $1, so only the key's own budget can refuse.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.execution.conftest import SET, TEAM, Rig, config, new_id, search

from web_router_gateway.admin.budgets import read_usage, set_budget
from web_router_gateway.admin.keys import DEFAULT_TEAM, create_key
from web_router_gateway.admin.operations import set_timezone
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.config import GatewayConfig
from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant
from web_router_gateway.execution.hold import reserve_hold
from web_router_gateway.storage.models import budget_reservations, budget_windows


def keyed(rig: Rig, micros: int, *, hard: bool, team: str = TEAM) -> Principal:
    """A new key on ``team`` with its own day budget of ``micros``."""
    kid = create_key(rig.engine, "agent").kid
    set_budget(rig.engine, kid, "day", micros, hard=hard)
    return Principal(Plane.DATA, kid, team, None, None, frozenset())


async def calls(
    rig: Rig, vendor: FakeVendor, principal: Principal, count: int, gateway: GatewayConfig | None = None
) -> list[int]:
    """Run ``count`` searches as ``principal``, by default under a $1 team day budget; each status, 402 when refused."""
    vendor.script("vendor-a", "search", *[Step.ok(0.001)] * count)
    gateway = gateway or config(teams=[{"id": TEAM, "budgets": [{"limit_usd": 1, "period": "day"}]}])
    executor = rig.executor(gateway, grants=lambda _: Grant(SET))
    statuses = []
    for n in range(count):
        try:
            await executor.run(principal, search(f"call {n}"), request_id=new_id())
            statuses.append(200)
        except ExecutionError as error:
            assert error.code is ExecutionCode.BUDGET_EXCEEDED
            statuses.append(error.status)
    return statuses


def windows(rig: Rig) -> dict[str, tuple[int, int]]:
    """Each window's spent and held amounts, by budget id."""
    columns = budget_windows.c.budget_id, budget_windows.c.spent_micros, budget_windows.c.reserved_micros
    with rig.engine.connect() as connection, connection.begin():
        return {str(row[0]): (int(row[1]), int(row[2])) for row in connection.execute(select(*columns))}


async def test_a_key_budget_refuses_while_the_team_has_room_and_both_are_charged(rig: Rig, vendor: FakeVendor) -> None:
    key = keyed(rig, 1500, hard=True)
    assert await calls(rig, vendor, key, 2) == [200, 402]
    assert len(vendor.ledger.calls) == 1
    spent = windows(rig)
    assert (spent[f"key:{key.kid}:day"], spent[f"team:{TEAM}:day"]) == ((1000, 0), (1000, 0))


async def test_a_soft_key_budget_never_refuses(rig: Rig, vendor: FakeVendor) -> None:
    key = keyed(rig, 1500, hard=False)
    assert await calls(rig, vendor, key, 3) == [200, 200, 200]
    assert windows(rig)[f"key:{key.kid}:day"] == (3000, 0)


async def test_a_call_one_budget_refuses_holds_nothing_on_the_others(rig: Rig, vendor: FakeVendor) -> None:
    key = keyed(rig, 500, hard=True)
    assert await calls(rig, vendor, key, 1) == [402]
    assert not vendor.ledger.calls
    assert all(held == 0 for _, held in windows(rig).values())
    with rig.engine.connect() as connection, connection.begin():
        assert "held" not in connection.execute(select(budget_reservations.c.state)).scalars().all()


async def test_a_key_on_a_team_the_config_does_not_name_is_held_to_its_own_budget(rig: Rig, vendor: FakeVendor) -> None:
    key = keyed(rig, 1500, hard=True, team=DEFAULT_TEAM)  # every admin-made key's team; no config names it
    assert await calls(rig, vendor, key, 2, config(teams=[])) == [200, 402]


@pytest.mark.parametrize("stored", [False, True])
def test_a_key_budget_holds_in_the_time_zone_in_force(rig: Rig, stored: bool) -> None:
    zone, now = "Pacific/Kiritimati", datetime(2026, 3, 9, 10, 1, tzinfo=UTC)  # 00:01 on 10 March there; not today
    gateway = config() if stored else config(budgets={"timezone": zone})
    if stored:
        set_timezone(rig.engine, zone, None)
    key = keyed(rig, 1500, hard=True)
    reserve_hold(rig.engine, gateway, key, new_id(), 1000, now)
    with pytest.raises(ExecutionError):
        reserve_hold(rig.engine, gateway, key, new_id(), 1000, now)
    [usage] = read_usage(rig.engine, key.kid, timezone=gateway.budgets.timezone, now=now)
    assert (usage.period_start, usage.reserved_micros) == ("2026-03-10T00:00:00+14:00", 1000)
