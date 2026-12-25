"""``GET /v1/me`` says when its team's budget refuses every call this period, without showing the team's spend."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.api.conftest import Rig
from tests.gateway.api.test_me import ME, OWN_TEAM, SEARCH, _key, _me
from tests.gateway.api.test_refusals import refusal
from tests.gateway.execution.conftest import config
from web_router_gateway.admin.keys import DEFAULT_TEAM, create_key
from web_router_gateway.admin.operations import set_timezone
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.budgets import reserve, settle
from web_router_gateway.config.schema_policy import BudgetSettings
from web_router_gateway.execution.windows import team_budget_used_up, windows_for
from web_router_gateway.storage.models import budget_windows


def _team(limit_usd: float) -> Any:
    return config(teams=[{"id": DEFAULT_TEAM, "budgets": [{"limit_usd": limit_usd, "period": "day"}]}])


async def _search(rig: Rig, app: Any, token: str) -> int:
    async with rig.client(app, token) as client:
        return (await client.post("/v1/search", json=SEARCH)).status_code


async def test_a_spent_team_budget_reads_as_used_up_for_every_key_of_the_team(rig: Rig, vendor: FakeVendor) -> None:
    app = rig.app(_team(0.001))
    _, budgeted = _key(rig, "budgeted")
    plain = create_key(rig.engine, "plain").token
    vendor.script("vendor-a", "search", Step.ok(0.001))
    assert (await _me(rig, budgeted, app))["team_budget_used_up"] is False
    assert await _search(rig, app, budgeted) == 200
    mine, theirs = await _me(rig, budgeted, app), await _me(rig, plain, app)
    assert mine["team_budget_used_up"] is True and mine["budgets"][0]["remaining_micros"] == 999_000
    assert theirs["team_budget_used_up"] is True and theirs["budgets"] == []
    assert set(theirs) == {"key", "capabilities", "budgets", "team_budget_used_up"}
    async with rig.client(app, plain) as client:
        refusal(await client.post("/v1/search", json=SEARCH), 402, "budget_exceeded")


async def test_room_left_in_the_team_budget_is_not_used_up(rig: Rig, vendor: FakeVendor) -> None:
    app = rig.app(_team(0.002))
    _, token = _key(rig, "ci-bot")
    vendor.script("vendor-a", "search", Step.ok(0.001))
    assert await _search(rig, app, token) == 200
    assert (await _me(rig, token, app))["team_budget_used_up"] is False


async def test_without_a_team_budget_the_field_is_null(rig: Rig) -> None:
    _, token = _key(rig, "ci-bot")
    assert (await _me(rig, token, rig.app(OWN_TEAM)))["team_budget_used_up"] is None
    assert (await _me(rig, token))["team_budget_used_up"] is None  # a team gateway.yaml does not list


async def test_a_new_period_is_not_used_up(rig: Rig, vendor: FakeVendor) -> None:
    gateway = _team(0.001)
    _, token = _key(rig, "ci-bot")
    vendor.script("vendor-a", "search", Step.ok(0.001))
    assert await _search(rig, rig.app(gateway), token) == 200
    now = datetime.now(UTC)
    with rig.engine.connect() as connection:
        assert team_budget_used_up(connection, gateway, DEFAULT_TEAM, now) is True
        assert team_budget_used_up(connection, gateway, DEFAULT_TEAM, now + timedelta(days=1)) is False
    async with rig.client(rig.app(gateway), token) as client:
        assert (await client.get(ME)).json()["team_budget_used_up"] is True


async def test_a_read_opens_no_window(rig: Rig) -> None:
    _, token = _key(rig, "ci-bot")
    assert (await _me(rig, token, rig.app(_team(0.001))))["team_budget_used_up"] is False
    with rig.engine.connect() as connection:
        assert connection.execute(select(func.count()).select_from(budget_windows)).scalar_one() == 0


def test_room_held_by_running_calls_is_not_used_up(rig: Rig) -> None:
    gateway, now = _team(0.001), datetime.now(UTC)
    principal = Principal(Plane.DATA, create_key(rig.engine, "ci-bot").kid, DEFAULT_TEAM, None, None, frozenset())
    with rig.engine.connect() as connection:
        held = windows_for(connection, gateway, principal, now)
        reserve(connection, "running", held, 1000, expires_at=int(now.timestamp()) + 60)
        assert team_budget_used_up(connection, gateway, DEFAULT_TEAM, now) is False


@pytest.mark.parametrize("configured", [False, True])
def test_a_spent_team_budget_stays_used_up_until_its_period_ends_after_a_zone_change(
    rig: Rig, configured: bool
) -> None:
    gateway, now = _team(0.001), datetime(2026, 12, 17, 16, tzinfo=UTC)
    principal = Principal(Plane.DATA, create_key(rig.engine, "ci-bot").kid, DEFAULT_TEAM, None, None, frozenset())
    with rig.engine.connect() as connection:
        reserve(connection, "spent", windows_for(connection, gateway, principal, now), 1000, expires_at=2**40)
        assert settle(connection, "spent", 1000)
    honolulu = "Pacific/Honolulu"  # still the 17th there until 10:00 UTC on the 18th
    if configured:
        gateway = gateway.model_copy(update={"budgets": BudgetSettings(timezone=honolulu)})
    else:
        set_timezone(rig.engine, honolulu, None)
    with rig.engine.connect() as connection:
        assert team_budget_used_up(connection, gateway, DEFAULT_TEAM, now + timedelta(hours=17)) is True
        assert team_budget_used_up(connection, gateway, DEFAULT_TEAM, now + timedelta(hours=18)) is False
