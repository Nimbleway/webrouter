"""A moved key's money: what it spent and what it holds stay with its old team; new calls count against the new one."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Engine, select

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.api.conftest import Rig
from tests.gateway.execution.conftest import config
from web_router_gateway.admin import moves
from web_router_gateway.admin.keys import DEFAULT_TEAM, create_key
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.budgets import reserve, settle
from web_router_gateway.execution.windows import windows_for
from web_router_gateway.storage.models import budget_windows

SEARCH = {"query": "gateway teams"}
DAY = [{"limit_usd": 1, "period": "day"}]
GATEWAY = config(teams=[{"id": DEFAULT_TEAM, "budgets": DAY}, {"id": "growth", "budgets": DAY}])


def _spent(engine: Engine) -> dict[str, int]:
    """Each team budget's spend, by team."""
    rows = select(budget_windows.c.budget_id, budget_windows.c.spent_micros)
    with engine.connect() as connection:
        found = connection.execute(rows).all()
    return {budget.split(":")[1]: spent for budget, spent in found if budget.startswith("team:")}


async def _search(rig: Rig, token: str) -> int:
    async with rig.client(rig.app(GATEWAY), token) as client:  # a new app: its key cache starts empty
        return (await client.post("/v1/search", json=SEARCH)).status_code


async def test_spend_stays_with_the_old_team_and_new_calls_count_against_the_new_one(
    rig: Rig, vendor: FakeVendor
) -> None:
    token = create_key(rig.engine, "deploy").token
    vendor.script("vendor-a", "search", Step.ok(0.001), Step.ok(0.002))
    assert await _search(rig, token) == 200
    moves.move(rig.engine, "deploy", DEFAULT_TEAM, "growth", ("growth",))
    assert await _search(rig, token) == 200
    assert _spent(rig.engine) == {DEFAULT_TEAM: 1000, "growth": 2000}


def test_a_call_held_before_the_move_settles_in_the_old_team(rig: Rig) -> None:
    now = datetime.now(UTC)
    key = create_key(rig.engine, "deploy")
    principal = Principal(Plane.DATA, key.kid, DEFAULT_TEAM, None, None, frozenset())
    with rig.engine.connect() as connection:
        reserve(connection, "running", windows_for(connection, GATEWAY, principal, now), 5000, expires_at=10**10)
    moves.move(rig.engine, "deploy", DEFAULT_TEAM, "growth", ("growth",))
    with rig.engine.connect() as connection:
        assert settle(connection, "running", 3000)
    assert _spent(rig.engine) == {DEFAULT_TEAM: 3000}
