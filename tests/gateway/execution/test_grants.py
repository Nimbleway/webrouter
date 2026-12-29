"""A key's grant from gateway.yaml, the grant's own checks, and the budget periods a call is held in."""

from __future__ import annotations

import contextlib
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from tests.gateway.execution.conftest import NARROW, TEAM, WIDE, Rig, config

from web_router_gateway.budgets import windows
from web_router_gateway.budgets.zones import store_timezone
from web_router_gateway.config import GatewayConfig
from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant, grant_for
from web_router_gateway.execution.windows import windows_for
from web_router_gateway.providers.keys import Route
from web_router_gateway.storage.models import budget_windows

SETS = {
    "credentials": [{"id": "c1", "vendor": "tavily", "values": {"api_key": "env:TEST_ONLY_KEY"}}],
    "credential_sets": [{"id": "first", "members": ["c1"]}, {"id": "second", "members": ["c1"]}],
}


def gateway(**sections: object) -> GatewayConfig:
    return GatewayConfig.model_validate({**SETS, "teams": [{"id": TEAM}], **sections})


def test_the_default_policy_sets_methods_and_cap() -> None:
    policy = {"default": {"methods": ["search"], "max_cost_per_call_usd": 0.0105}}
    grant = grant_for(gateway(policy=policy), NARROW)
    assert grant == Grant("first", methods=frozenset({"search"}), max_cost_micros=10500)


def test_a_teams_lane_splits_its_calls_across_its_credential_sets_by_weight() -> None:
    lanes = [{"id": "fast", "sets": [{"set": "first"}, {"set": "second", "weight": 3}]}]
    on_lane = gateway(lanes=lanes, teams=[{"id": TEAM, "lane": "fast"}])
    drawn = Counter(grant_for(on_lane, NARROW).credential_set for _ in range(4000))
    assert drawn.keys() == {"first", "second"}
    assert abs(drawn["second"] - 3000) < 200  # over 7 standard deviations: chance alone does not fail this


def test_a_lane_draws_the_set_and_the_teams_profile_routes_on_whichever_it_drew() -> None:
    lanes = [{"id": "fast", "sets": [{"set": "first"}, {"set": "second", "weight": 3}]}]
    routing = {"profiles": [{"id": "cheap", "router": "optimize_for", "options": {"optimize_for": "cost"}}]}
    on_lane = gateway(lanes=lanes, routing=routing, teams=[{"id": TEAM, "lane": "fast", "profile": "cheap"}])
    routes = {grant_for(on_lane, NARROW).route(None) for _ in range(200)}
    assert routes == {Route("first", profile="cheap"), Route("second", profile="cheap")}


@pytest.mark.parametrize(
    ("sets", "reason"),
    [
        (
            [{"set": "exa"}, {"set": "twin"}, {"set": "brave"}, {"set": "first"}],
            "lanes.fast.sets: every set of a lane must hold the same vendors, .* differ from exa: brave, first",
        ),
        ([{"set": "first"}, {"set": "first", "weight": 3}], "lanes.fast.sets: duplicate id 'first'"),
        ([{"set": "first", "weight": 0}], "greater than or equal to 1"),
        ([{"set": "first", "weight": True}], "must be a number, not true or false"),
        ([{"set": "first", "weight": 10**400}], "less than or equal to 1000"),
    ],
)
def test_a_lane_that_cannot_split_its_calls_is_refused_as_it_loads(sets: list[dict[str, object]], reason: str) -> None:
    more = [{"id": one, "vendor": one, "values": {"api_key": "env:TEST_ONLY_KEY"}} for one in ("exa", "brave")]
    credentials = [*SETS["credentials"], *more]
    known = [*SETS["credential_sets"], *({"id": one["id"], "members": ["c1", one["id"]]} for one in more)]
    known.append({"id": "twin", "members": ["exa", "c1"]})
    with pytest.raises(ValidationError, match=reason):
        gateway(credentials=credentials, credential_sets=known, lanes=[{"id": "fast", "sets": sets}])


def test_no_credential_set_means_nothing_can_run() -> None:
    with pytest.raises(ExecutionError) as caught:
        grant_for(GatewayConfig.model_validate({}), NARROW)
    assert caught.value.code is ExecutionCode.CREDENTIALS_UNAVAILABLE


def test_admit_follows_the_grant() -> None:
    grant = Grant("first", methods=frozenset({"search"}), providers=frozenset({"vendor-a"}))
    attempt = SimpleNamespace
    assert grant.admit(attempt(tool="search", provider="vendor-a"))  # type: ignore[arg-type]
    assert not grant.admit(attempt(tool="search", provider="vendor-b"))  # type: ignore[arg-type]
    assert not grant.admit(attempt(tool="answer", provider="vendor-a"))  # type: ignore[arg-type]
    assert Grant("first").admit(attempt(tool="answer", provider="any"))  # type: ignore[arg-type]


def test_a_method_the_pipeline_does_not_serve_is_refused_even_without_a_method_list() -> None:
    with pytest.raises(ExecutionError) as caught:
        Grant("first").check("research", "auto")
    assert caught.value.code is ExecutionCode.METHOD_NOT_ALLOWED


@pytest.mark.parametrize("provider", ["max", "MAX"])
def test_the_racing_profile_is_refused_whatever_its_case(provider: str) -> None:
    with pytest.raises(ExecutionError) as caught:
        Grant("first").check("search", provider)
    assert caught.value.code is ExecutionCode.VENDOR_NOT_ALLOWED


def test_budget_windows_are_opened_once_per_period(rig: Rig) -> None:
    gateway = config(
        teams=[{"id": TEAM, "budgets": [{"limit_usd": 1, "period": "day"}]}], budgets={"timezone": "Asia/Tokyo"}
    )
    now = datetime(2026, 3, 4, 12, tzinfo=UTC)
    with rig.engine.connect() as connection:
        first = windows_for(connection, gateway, WIDE, now)
        again = windows_for(connection, gateway, WIDE, now)
        with connection.begin():
            rows = connection.execute(
                select(budget_windows.c.budget_id, budget_windows.c.period_start, budget_windows.c.hard)
            ).all()
    assert first == again
    start = "2026-03-04"  # the key the release before schema 10 looks for, so both share one window
    assert sorted(rows) == [(f"key:{WIDE.kid}", start, False), (f"team:{TEAM}:day", start, True)]


def test_team_windows_open_in_one_order_however_the_file_lists_them(rig: Rig) -> None:
    listed = [{"limit_usd": 1, "period": period} for period in ("month", "day")]
    with rig.engine.connect() as connection:
        windows_for(connection, config(teams=[{"id": TEAM, "budgets": listed}]), WIDE, datetime.now(UTC))
        opened = connection.execute(select(budget_windows.c.budget_id).order_by(budget_windows.c.id)).scalars().all()
    assert opened == [f"key:{WIDE.kid}", f"team:{TEAM}:day", f"team:{TEAM}:month"]


def test_a_zone_change_opens_no_second_team_window_until_the_period_ends(rig: Rig) -> None:
    gateway = config(teams=[{"id": TEAM, "budgets": [{"limit_usd": 1, "period": "day"}]}])
    evening = datetime(2026, 3, 4, 16, tzinfo=UTC)  # already the 5th in Tokyo
    midnight = datetime(2026, 3, 5, tzinfo=UTC)
    with rig.engine.connect() as connection:
        before = windows_for(connection, gateway, WIDE, evening)
        with connection.begin():
            store_timezone(connection, "Asia/Tokyo")
        assert windows_for(connection, gateway, WIDE, midnight - timedelta(seconds=1)) == before
        after = windows_for(connection, gateway, WIDE, midnight)
        with connection.begin():
            starts = connection.execute(select(budget_windows.c.period_start).where(budget_windows.c.id.in_(after)))
            assert set(starts.scalars()) == {"2026-03-05"}
    assert not set(before) & set(after)


def test_calls_that_disagree_on_the_time_zone_share_one_window(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    looked = threading.Barrier(2)
    real = windows.current_window

    def both_look_first(*args: Any) -> Any:
        found = real(*args)
        with contextlib.suppress(threading.BrokenBarrierError):
            looked.wait(0.5)  # breaks once one call waits for the other
        return found

    def call(zone: str) -> list[int]:
        teams = [{"id": TEAM, "budgets": [{"limit_usd": 1, "period": "day"}]}]
        with rig.engine.connect() as connection:
            now = datetime(2026, 3, 4, 16, tzinfo=UTC)  # the 4th in UTC, already the 5th in Tokyo
            return windows_for(connection, config(teams=teams, budgets={"timezone": zone}), WIDE, now)

    monkeypatch.setattr(windows, "current_window", both_look_first)
    with ThreadPoolExecutor(2) as pool:
        utc, tokyo = pool.map(call, ["UTC", "Asia/Tokyo"])
    assert utc == tokyo
