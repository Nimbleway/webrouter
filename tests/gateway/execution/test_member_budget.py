"""The keys a member made share one hard budget, which outlives the credential it was set with.

``vendor-a`` costs 0.001 a call and the budget is 0.0015, so it takes one call and refuses the next.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import threading
from typing import Any

import pytest
from sqlalchemy import Engine
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.execution.conftest import SET, TEAM, Rig, new_id, search
from tests.gateway.execution.test_key_budgets import calls, windows

from web_router_gateway.admin import members, operations, teams
from web_router_gateway.auth import Authenticator, KeyCache, Plane, Principal
from web_router_gateway.execution import ExecutionError, Grant
from web_router_gateway.storage.models.members import member_budget_id

LOCKED = (TEAM,)
SPENT = [200, 402]


def _credential(
    engine: Engine, member: str = "ana", period: str = "day", limit_usd: str = "0.0015", team: str = TEAM
) -> Principal:
    token, _ = members.issue(engine, team, member, period=period, limit_usd=limit_usd, locked=LOCKED)
    return Authenticator(Plane.MEMBER, KeyCache(engine)).authenticate(f"Bearer {token}")


def _key(engine: Engine, holder: Principal, name: str) -> Principal:
    """The virtual key ``holder`` makes, as the data listener reads it."""
    token, _ = members.create_own(engine, str(holder.team), holder.kid, name)
    return Authenticator(Plane.DATA, KeyCache(engine)).authenticate(f"Bearer {token}")


@pytest.fixture
def ana(rig: Rig) -> Principal:
    teams.add_member(rig.engine, TEAM, "ana", LOCKED)
    return _credential(rig.engine)


async def test_every_key_a_member_made_spends_the_same_budget(rig: Rig, vendor: FakeVendor, ana: Principal) -> None:
    second, first, _ = (_key(rig.engine, ana, name) for name in ("second", "first", "third"))
    assert await calls(rig, vendor, first, 1) == [200]
    assert await calls(rig, vendor, second, 1) == [402]
    assert windows(rig)[member_budget_id(TEAM, "ana", "day")] == (1000, 0)
    listed = members.list_own(rig.engine, TEAM, ana.kid, "UTC")
    assert [key["name"] for key in listed["keys"]] == ["first", "second", "third"]
    shown = listed["budget"]
    assert (shown["spent_micros"], shown["remaining_micros"], shown["hard"]) == (1000, 500, True)


async def test_another_member_has_a_budget_of_their_own(rig: Rig, vendor: FakeVendor, ana: Principal) -> None:
    assert await calls(rig, vendor, _key(rig.engine, ana, "ana"), 2) == SPENT
    teams.create_team(rig.engine, "sales", LOCKED)
    for team, member in ((TEAM, "bob"), ("sales", "ana")):  # a teammate, and a namesake in another team
        teams.add_member(rig.engine, team, member, LOCKED)
        holder = _credential(rig.engine, member, team=team)
        assert await calls(rig, vendor, _key(rig.engine, holder, member + "-key"), 2) == SPENT


async def test_two_keys_calling_at_once_never_pass_the_shared_limit(
    rig: Rig, vendor: FakeVendor, ana: Principal, monkeypatch: pytest.MonkeyPatch
) -> None:
    reserving = importlib.import_module("web_router_gateway.budgets.reserve")
    looked, real = threading.Barrier(2), reserving.classify

    def both_look_first(*args: Any) -> Any:
        found = real(*args)
        with contextlib.suppress(threading.BrokenBarrierError):
            looked.wait(0.5)  # breaks once one call waits for the other's lock
        return found

    monkeypatch.setattr(reserving, "classify", both_look_first)
    vendor.script("vendor-a", "search", *[Step.ok(0.001)] * 2)
    executor = rig.executor(grants=lambda _: Grant(SET))
    own = [_key(rig.engine, ana, name) for name in ("first", "second")]
    done = await asyncio.gather(
        *(executor.run(key, search(key.kid), request_id=new_id()) for key in own), return_exceptions=True
    )
    [refused] = [answer for answer in done if isinstance(answer, BaseException)]
    assert isinstance(refused, ExecutionError) and refused.status in (402, 429)  # 429 while the other still holds it
    assert len(vendor.ledger.calls) == 1
    assert windows(rig)[member_budget_id(TEAM, "ana", "day")] == (1000, 0)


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
    for period, after, spent in (("day", 402, 1000), ("lifetime", 200, 2000)):
        key = _key(rig.engine, _credential(rig.engine, period=period), period)
        assert await calls(rig, vendor, key, 2) == SPENT
        holder = _credential(rig.engine, period=period, limit_usd="0.0025")
        assert await calls(rig, vendor, key, 1) == [after]
        assert members.list_own(rig.engine, TEAM, holder.kid, "UTC")["budget"]["spent_micros"] == spent
