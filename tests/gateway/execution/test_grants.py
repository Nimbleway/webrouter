"""A key's grant from gateway.yaml, the grant's own checks, and the budget periods a call is held in."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from tests.gateway.execution.conftest import NARROW, TEAM

from web_router_gateway.auth import Plane, Principal
from web_router_gateway.config import GatewayConfig
from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant, grant_for
from web_router_gateway.execution.windows import period_start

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


def test_a_teams_lane_picks_its_credential_set() -> None:
    lanes = [{"id": "fast", "sets": [{"set": "second"}]}]
    grant = grant_for(gateway(lanes=lanes, teams=[{"id": TEAM, "lane": "fast"}]), NARROW)
    assert grant.credential_set == "second"


def test_no_credential_set_means_nothing_can_run() -> None:
    with pytest.raises(ExecutionError) as caught:
        grant_for(GatewayConfig.model_validate({}), NARROW)
    assert caught.value.code is ExecutionCode.CREDENTIALS_UNAVAILABLE


def test_an_admin_key_has_no_grant() -> None:
    admin = Principal(Plane.ADMIN, "kidadmin00001", None, None, "ops", frozenset())
    with pytest.raises(ExecutionError) as caught:
        grant_for(gateway(), admin)
    assert (caught.value.status, caught.value.code) == (403, ExecutionCode.KEY_NOT_ALLOWED)


@pytest.mark.parametrize(
    ("method", "provider", "code"),
    [
        ("research", "auto", ExecutionCode.METHOD_NOT_ALLOWED),
        ("extract", "auto", ExecutionCode.METHOD_NOT_ALLOWED),
        ("search", "vendor-b", ExecutionCode.VENDOR_NOT_ALLOWED),
    ],
)
def test_check_refuses_outside_the_grant(method: str, provider: str, code: ExecutionCode) -> None:
    grant = Grant("first", methods=frozenset({"search"}), providers=frozenset({"vendor-a"}))
    with pytest.raises(ExecutionError) as caught:
        grant.check(method, provider)
    assert caught.value.code is code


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
    assert period_start(period, late_utc, "Asia/Tokyo") == f"{expected}T00:00:00+09:00"


def test_a_period_starts_with_the_offset_of_its_own_wall_clock() -> None:
    after_dst = datetime(2026, 3, 31, 12, tzinfo=UTC)  # Berlin is at +02:00 now, but the month began at +01:00
    assert period_start("month", after_dst, "Europe/Berlin") == "2026-03-01T00:00:00+01:00"


@pytest.mark.parametrize(
    ("period", "now"), [("day", datetime(2026, 3, 4)), ("fortnight", datetime(2026, 3, 4, tzinfo=UTC))]
)
def test_a_naive_moment_or_an_unknown_period_is_refused(period: str, now: datetime) -> None:
    with pytest.raises(ValueError):
        period_start(period, now, "UTC")
