"""The ``limits`` section of gateway.yaml, and a team's own limits."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from tests.gateway.limits.conftest import principal
from web_router_gateway.config import GatewayConfig, load_config
from web_router_gateway.limits import Admission, LimitPolicy, Scope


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
        {"key": {"max_concurrency": True}},
        {"team": {"rpm": True}},
        {"wait_seconds": True},
        {"key": {"burst": 3}},
    ],
)
def test_bad_limits_are_refused(limits: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        GatewayConfig.model_validate({"limits": limits})


@pytest.mark.parametrize(("own", "rpm"), [("{rpm: null}", 60), ("{}", 60), ("null", 60), ("{rpm: 5}", 5)])
def test_a_team_limit_that_sets_nothing_keeps_the_team_default(tmp_path: Path, own: str, rpm: int) -> None:
    path = tmp_path / "gateway.yaml"
    path.write_text(f"limits: {{team: {{rpm: 60, max_concurrency: 8}}}}\nteams: [{{id: research, limits: {own}}}]\n")
    scopes = LimitPolicy.from_config(load_config(path, environ={}).config).scopes(principal())
    assert dict(scopes)[Scope("team", "research")].rpm == rpm
