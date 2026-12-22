"""A budget set on a virtual key holds on its paid calls, beside its team's budgets.

``vendor-a`` costs 0.001 a call. The team has a day budget of $1, so only the key's own budget can refuse.
"""

from __future__ import annotations

from sqlalchemy import select
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.execution.conftest import SET, TEAM, Rig, config, new_id, search

from web_router_gateway.admin.budgets import set_budget
from web_router_gateway.admin.keys import create_key
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant
from web_router_gateway.storage.models import budget_reservations, budget_windows


def keyed(rig: Rig, micros: int, *, hard: bool) -> Principal:
    """A new key with its own day budget of ``micros``."""
    kid = create_key(rig.engine, "agent").kid
    set_budget(rig.engine, kid, "day", micros, hard=hard)
    return Principal(Plane.DATA, kid, TEAM, None, None, frozenset())


async def calls(rig: Rig, vendor: FakeVendor, principal: Principal, count: int) -> list[int]:
    """Run ``count`` searches as ``principal`` under a $1 team day budget; each status, 402 when refused."""
    vendor.script("vendor-a", "search", *[Step.ok(0.001)] * count)
    executor = rig.executor(
        config(teams=[{"id": TEAM, "budgets": [{"limit_usd": 1, "period": "day"}]}]), grants=lambda _: Grant(SET)
    )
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
