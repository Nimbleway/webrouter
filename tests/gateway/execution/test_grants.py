"""A key's grant from gateway.yaml, the grant's own checks, and the budget periods a call is held in."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from tests.gateway.execution.conftest import NARROW, TEAM, WIDE, Rig, config

from web_router_gateway.config import GatewayConfig
from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant, grant_for
from web_router_gateway.execution.windows import period_start, windows_for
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


@pytest.mark.parametrize(
    ("sets", "reason"),
    [
        ([{"set": "first"}, {"set": "other"}], "lanes.fast.sets: every set of a lane must hold the same vendors"),
        ([{"set": "first"}, {"set": "first", "weight": 3}], "lanes.fast.sets: duplicate id 'first'"),
        ([{"set": "first", "weight": 0}], "greater than or equal to 1"),
        ([{"set": "first", "weight": True}], "must be a number, not true or false"),
        ([{"set": "first", "weight": 10**400}], "less than or equal to 1000"),
    ],
)
def test_a_lane_that_cannot_split_its_calls_is_refused_as_it_loads(sets: list[dict[str, object]], reason: str) -> None:
    credentials = [*SETS["credentials"], {"id": "c2", "vendor": "exa", "values": {"api_key": "env:TEST_ONLY_KEY"}}]
    known = [*SETS["credential_sets"], {"id": "other", "members": ["c1", "c2"]}]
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


@pytest.mark.parametrize(
    ("period", "expected"),
    [("day", "2026-03-05"), ("week", "2026-03-02"), ("month", "2026-03-01")],
)
def test_periods_start_in_the_budget_timezone(period: str, expected: str) -> None:
    late_utc = datetime(2026, 3, 4, 23, 30, tzinfo=UTC)  # already Thursday the 5th in Tokyo
    assert period_start(period, late_utc, "Asia/Tokyo") == expected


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
    gateway = config(teams=[{"id": TEAM, "budgets": [{"limit_usd": 1, "period": "day"}]}])
    now = datetime(2026, 3, 4, 12, tzinfo=UTC)
    with rig.engine.connect() as connection:
        first = windows_for(connection, gateway, WIDE, now)
        again = windows_for(connection, gateway, WIDE, now)
        with connection.begin():
            rows = connection.execute(select(budget_windows.c.budget_id, budget_windows.c.hard)).all()
    assert first == again
    assert sorted(rows) == [(f"key:{WIDE.kid}", False), (f"team:{TEAM}:day", True)]
