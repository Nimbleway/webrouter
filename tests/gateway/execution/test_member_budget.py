"""The keys a member made share one hard budget, which outlives the credential it was set with.

``vendor-a`` costs 0.001 a call and the budget is 0.0015, so it takes one call and refuses the next.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine
from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.execution.conftest import TEAM, Rig
from tests.gateway.execution.test_key_budgets import calls, windows

from web_router_gateway.admin import members, operations, teams
from web_router_gateway.auth import Authenticator, KeyCache, Plane, Principal
from web_router_gateway.budgets.key_windows import open_member_window
from web_router_gateway.storage.models.members import member_budget_id

LOCKED = (TEAM,)
SPENT = [200, 402]


def _credential(engine: Engine, member: str = "ana", period: str = "day", limit_usd: str = "0.0015") -> Principal:
    token, _ = members.issue(engine, TEAM, member, period=period, limit_usd=limit_usd, locked=LOCKED)
    return Authenticator(Plane.MEMBER, KeyCache(engine)).authenticate(f"Bearer {token}")


def _key(engine: Engine, holder: Principal, name: str) -> Principal:
    """The virtual key ``holder`` makes, as the data listener reads it."""
    token, _ = members.create_own(engine, TEAM, holder.kid, name)
    return Authenticator(Plane.DATA, KeyCache(engine)).authenticate(f"Bearer {token}")


@pytest.fixture
def ana(rig: Rig) -> Principal:
    teams.add_member(rig.engine, TEAM, "ana", LOCKED)
    return _credential(rig.engine)


async def test_every_key_a_member_made_spends_the_same_budget(rig: Rig, vendor: FakeVendor, ana: Principal) -> None:
    first, second = _key(rig.engine, ana, "first"), _key(rig.engine, ana, "second")
    assert await calls(rig, vendor, first, 1) == [200]
    assert await calls(rig, vendor, second, 1) == [402]
    assert windows(rig)[member_budget_id(TEAM, "ana", "day")] == (1000, 0)
    shown = members.list_own(rig.engine, TEAM, ana.kid, "UTC")["budget"]
    assert (shown["spent_micros"], shown["remaining_micros"], shown["hard"]) == (1000, 500, True)


async def test_another_member_has_a_budget_of_their_own(rig: Rig, vendor: FakeVendor, ana: Principal) -> None:
    assert await calls(rig, vendor, _key(rig.engine, ana, "ana"), 2) == SPENT
    teams.add_member(rig.engine, TEAM, "bob", LOCKED)
    assert await calls(rig, vendor, _key(rig.engine, _credential(rig.engine, "bob"), "bob"), 2) == SPENT


async def test_a_new_credential_never_resets_the_spend(rig: Rig, vendor: FakeVendor, ana: Principal) -> None:
    old = _key(rig.engine, ana, "old")
    assert await calls(rig, vendor, old, 2) == SPENT
    new = _key(rig.engine, _credential(rig.engine), "new")
    assert await calls(rig, vendor, old, 1) + await calls(rig, vendor, new, 1) == [402, 402]


async def test_leaving_and_joining_again_never_resets_the_spend(rig: Rig, vendor: FakeVendor, ana: Principal) -> None:
    old = _key(rig.engine, ana, "old")
    assert await calls(rig, vendor, old, 2) == SPENT
    teams.remove_member(rig.engine, TEAM, "ana", LOCKED)
    teams.add_member(rig.engine, TEAM, "ana", LOCKED)
    operations.set_enabled(rig.engine, "old", True, TEAM, LOCKED)
    assert await calls(rig, vendor, old, 1) == [402]  # its budget holds before a new credential is issued
    assert await calls(rig, vendor, _key(rig.engine, _credential(rig.engine), "new"), 1) == [402]


async def test_a_new_limit_applies_at_once_to_a_lifetime_budget_alone(
    rig: Rig, vendor: FakeVendor, ana: Principal
) -> None:
    for period, after in (("day", 402), ("lifetime", 200)):
        key = _key(rig.engine, _credential(rig.engine, period=period), period)
        assert await calls(rig, vendor, key, 2) == SPENT
        _credential(rig.engine, period=period, limit_usd="0.0025")
        assert await calls(rig, vendor, key, 1) == [after]


def test_a_new_period_type_starts_a_budget_of_its_own(rig: Rig, ana: Principal) -> None:
    now = datetime(2026, 6, 1, 12, tzinfo=UTC)  # a Monday: a day, a week and a month all start here
    opened = set()
    for period in ("day", "week", "month", "lifetime"):
        members.issue(rig.engine, TEAM, "ana", period=period, limit_usd="1", locked=LOCKED)
        with rig.engine.connect() as connection:
            opened.add(open_member_window(connection, TEAM, "ana", timezone="UTC", now=now))
    assert len(opened) == 4
