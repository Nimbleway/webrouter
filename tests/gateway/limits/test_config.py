"""The ``limits`` section of gateway.yaml, and a team's own limits."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tests.gateway.limits.conftest import principal
from web_router_gateway.config import GatewayConfig
from web_router_gateway.limits import Admission, LimitCode, LimitError, LimitPolicy, Scope


def test_limits_default_to_open() -> None:
    config = GatewayConfig()
    assert LimitPolicy.from_config(config).scopes(principal()) == []
    assert Admission.from_config(config).wait == 0


def test_config_names_key_team_and_per_team_limits() -> None:
    config = GatewayConfig.model_validate(
        {
            "limits": {"key": {"rpm": 60}, "team": {"max_concurrency": 8}, "wait_seconds": 2},
            "teams": [{"id": "research", "limits": {"max_concurrency": 2}}, {"id": "ops"}],
        }
    )
    policy = LimitPolicy.from_config(config)
    research = policy.scopes(principal(team="research"))
    assert [(scope, limit.max_concurrency, limit.rpm) for scope, limit in research] == [
        (Scope("key", "kid000000001"), None, 60),
        (Scope("team", "research"), 2, None),
    ]
    assert policy.scopes(principal(team="ops"))[1][1].max_concurrency == 8
    assert Admission.from_config(config).wait == 2


@pytest.mark.parametrize(
    "limits",
    [
        {"key": {"max_concurrency": 0}},
        {"team": {"rpm": 0}},
        {"wait_seconds": -1},
        {"wait_seconds": 61},
        {"wait_seconds": float("nan")},
        {"wait_seconds": float("inf")},
        {"key": {"burst": 3}},
    ],
)
def test_bad_limits_are_refused(limits: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        GatewayConfig.model_validate({"limits": limits})


def test_limit_refusals_are_not_budget_refusals() -> None:
    assert {code.value for code in LimitCode} == {"concurrency_limited", "rate_limited"}
    refusal = LimitError(LimitCode.RATE_LIMITED, "team", 0.2)
    assert (refusal.status, refusal.retry_after) == (429, 1)
    assert "budget" not in refusal.message
    assert LimitError(LimitCode.CONCURRENCY_LIMITED, "key", 0).retry_after == 1
