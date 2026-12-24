"""``PreferredRouter`` and ``router="preferred"`` keep working for one release, with a migration warning."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import warnings
from collections.abc import Callable
from typing import Any

import pytest

from web_router import OptimizeForRouter, PreferredRouter, WebRouter
from web_router.constants_mcp import ENV_MCP_ROUTER
from web_router.constants_mcp_router import ENV_MCP_ROUTER_CONFIG
from web_router.exceptions import ConfigurationError
from web_router.routing.contract import Candidate, RouteRequest
from web_router.routing.registry import resolve_router

REQUEST = RouteRequest(
    prompt="q",
    deadline_s=1.0,
    candidates=(
        Candidate(tool="search", provider="exa", est_cost_usd=0.01, est_latency_s=1.0),
        Candidate(tool="search", provider="tavily", est_cost_usd=0.0, est_latency_s=2.0),
    ),
)
SPELLINGS: dict[str, Callable[..., Any]] = {
    "class": PreferredRouter,
    "name": lambda **config: resolve_router("preferred", config)[0],
}


@pytest.mark.parametrize("build", SPELLINGS.values(), ids=SPELLINGS)
@pytest.mark.parametrize(
    ("config", "goal"),
    [
        ({"prefer": "cheap"}, "cost"),
        ({"prefer": "fast"}, "speed"),
        ({"prefer": "accurate"}, "quality"),
        ({"optimize_for": "balanced"}, "balanced"),
        ({"prefer": "cheap", "optimize_for": "speed"}, "speed"),
    ],
)
def test_the_old_spelling_warns_once_at_the_callers_line_and_routes_as_the_new_one(
    build: Callable[..., Any], config: dict[str, Any], goal: Any
) -> None:
    with pytest.warns(DeprecationWarning, match=rf"use OptimizeForRouter\('{goal}'\)") as caught:
        router = build(**config)
    assert [warning.filename for warning in caught] == [__file__]
    assert router.route(REQUEST) == OptimizeForRouter(goal).route(REQUEST)


def test_the_record_keeps_the_name_the_router_was_built_by() -> None:
    with pytest.warns(DeprecationWarning):
        old = WebRouter(router="preferred", router_config={"prefer": "cheap"})
    new = WebRouter(router="optimize_for", router_config={"optimize_for": "cost"})
    assert [router.plan("q").decision.router for router in (old, new)] == ["preferred", "optimize_for"]


@pytest.mark.parametrize("prefer", [None, "balanced", "cheep"])
def test_it_needs_a_goal_or_a_known_preference_and_does_not_warn_when_refused(prefer: Any) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        with pytest.raises(ConfigurationError, match="preferred router takes optimize_for="):
            PreferredRouter(prefer)


@pytest.mark.parametrize(
    ("name", "config", "said"),
    [
        ("preferred", {"prefer": "cheap"}, "the preferred router is deprecated"),
        ("cheapest_first", None, "cheapest_first is deprecated"),
        ("data-driven", {"prefer": "cheap"}, "prefer='cheap'"),
        (
            "fallback",
            {"routers": [{"name": "preferred", "optimize_for": "cost"}]},
            "the preferred router is deprecated",
        ),
        ("optimize_for", {"optimize_for": "cost"}, None),
    ],
)
def test_the_mcp_command_says_it_on_stderr(name: str, config: dict[str, Any] | None, said: str | None) -> None:
    """Python hides a DeprecationWarning by default, and stderr is all the person who runs the server sees."""
    env = {key: value for key, value in os.environ.items() if key != "PYTHONWARNINGS"} | {ENV_MCP_ROUTER: name}
    if config is not None:
        env[ENV_MCP_ROUTER_CONFIG] = json.dumps(config)
    served = subprocess.run(
        [sys.executable, "-c", "from web_router.mcp_cli import main; main([])"],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert "DeprecationWarning" not in served.stdout, "stdout is the protocol's"
    if said is None:
        assert "DeprecationWarning" not in served.stderr
    else:
        assert f"DeprecationWarning: {said}" in served.stderr
