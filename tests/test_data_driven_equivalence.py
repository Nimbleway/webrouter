"""The ``webrouter-data-driven`` plugin decides as the built-in data-driven router does, over every golden prompt.

For each golden prompt, config and budget, a plan builds the request the built-in router is shown; the built-in
answers it in process and the plugin answers the same request as wire JSON. Both answers are read back from the
wire, as web-router reads a plugin's, and must be equal field for field: tool, candidates in order, estimated
costs and reason. What the plugin describes -- the modes it asks to be shown and the measured costs it prices
with -- must equal the built-in's.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.candidates_helpers import _TABLES, clear_keys, set_keys
from web_router import Budget, Plan, RouteDecision, RouteRequest, WebRouter
from web_router.constants import ENV_BY_PROVIDER
from web_router.routing.contract import Candidate
from web_router.routing.data_driven import DataDrivenRouter as BuiltIn
from web_router.routing.plugin_router import PluginRouter
from web_router.routing.plugin_testing import _cases
from web_router.routing.plugins import plugin_factory
from web_router.routing.registry import register_router, unregister_router
from web_router.routing.wire import decision_from_wire, decision_to_wire, request_to_wire

plugin_module = pytest.importorskip("webrouter_data_driven")
Plugin = plugin_module.DataDrivenRouter

GOLDEN = Path(__file__).parent / "data" / "data_driven" / "golden.jsonl.gz"
CONFIGS = [{}, {"browse": True}, {"prefer": "cheap"}, {"prefer": "fast"}, {"prefer": "accurate"}]
BUDGETS = [None, Budget(max_cost_usd=0.006), Budget(max_cost_usd=0.5), Budget(time_limit_s=5.0, strict=True)]
ALL_BACKENDS = sorted({name for table in _TABLES for name in table} | {n for n, var in ENV_BY_PROVIDER.items() if var})
SHOWN: list[RouteRequest] = []
COUNTS: dict[str, int] = {}


def _golden() -> list[str]:
    return [json.loads(line)[0] for line in gzip.decompress(GOLDEN.read_bytes()).decode("utf-8").splitlines()]


def _prompts() -> list[str]:
    """The golden prompts a plan takes: web-router refuses a blank one before any router is asked."""
    return [prompt for prompt in _golden() if prompt.strip()]


def _kit_pool() -> tuple[Candidate, ...]:
    pool = {c.id: c for req in _cases().values() for c in req.candidates}
    return tuple(pool.values())


class Recording(BuiltIn):
    """The built-in router, keeping each request a plan shows it."""

    def route(self, req: RouteRequest) -> RouteDecision:
        SHOWN.append(req)
        return super().route(req)


@pytest.fixture
def every_backend(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    set_keys(clear_keys(monkeypatch), *ALL_BACKENDS)
    register_router("recording", Recording)
    yield
    unregister_router("recording")
    SHOWN.clear()


def _as_read(decision: RouteDecision) -> RouteDecision:
    return decision_from_wire(decision_to_wire(decision))


def _differ(requests: list[RouteRequest], config: dict[str, Any]) -> list[str]:
    plugin, built_in, differ = Plugin(**config), BuiltIn(**config), []
    for req in requests:  # the built-in sees the request itself; the plugin, every candidate as wire JSON
        if decision_from_wire(plugin.route(request_to_wire(req, limit=None))) != _as_read(built_in.route(req)):
            differ.append(req.prompt)
    return differ


@pytest.mark.usefixtures("every_backend")
@pytest.mark.parametrize("config", CONFIGS, ids=json.dumps)
def test_every_golden_prompt_a_plan_shows_the_router_is_decided_the_same(config: dict[str, Any]) -> None:
    prompts = _prompts()
    with WebRouter(router="recording", router_config=config) as router:
        for budget in BUDGETS:
            for prompt in prompts:
                router.plan(prompt, budget=budget)
    assert len(SHOWN) == len(prompts) * len(BUDGETS)
    assert max(len(req.candidates) for req in SHOWN) > 10
    differ = _differ(SHOWN, config)
    COUNTS[f"plans {json.dumps(config)}"] = len(SHOWN)
    assert not differ, f"{len(differ)} of {len(SHOWN)} requests decided differently, first {differ[:3]!r}"


@pytest.mark.parametrize("config", CONFIGS, ids=json.dumps)
def test_every_golden_prompt_blank_too_is_decided_the_same_over_the_kits_candidates(config: dict[str, Any]) -> None:
    pool = _kit_pool()
    requests = [
        RouteRequest(prompt=prompt, candidates=pool, deadline_s=1.0, budget=budget)
        for budget in BUDGETS
        for prompt in _golden()
    ]
    differ = _differ(requests, config)
    COUNTS[f"kit {json.dumps(config)}"] = len(requests)
    assert not differ, f"{len(differ)} of {len(requests)} prompts decided differently, first {differ[:3]!r}"


@pytest.mark.parametrize("config", CONFIGS, ids=json.dumps)
def test_it_describes_the_same_modes_and_measured_costs(config: dict[str, Any]) -> None:
    adapted, native = PluginRouter("data-driven", Plugin(**config)), BuiltIn(**config)
    assert dict(adapted.measured_costs) == native.measured_costs
    assert {k: tuple(v) for k, v in adapted.extra_modes.items()} == {k: tuple(v) for k, v in native.extra_modes.items()}
    assert (tuple(adapted.route_tools), adapted.route_modes) == (native.route_tools, native.route_modes)


def _plan(plan: Plan) -> tuple[Any, ...]:
    """A plan without what differs on every call: the decision's id and how long the router took."""
    record = plan.decision.model_copy(update={"decision_id": "", "router_ms": 0.0})
    return plan.tool, plan.params, plan.providers, record


@pytest.mark.usefixtures("every_backend")
@pytest.mark.parametrize("config", CONFIGS, ids=json.dumps)
def test_a_plan_through_the_entry_point_is_the_built_ins_plan(config: dict[str, Any]) -> None:
    factory = plugin_factory("data-driven")
    assert factory is not None, "webrouter-data-driven registers no data-driven entry point"
    register_router("from-package", factory)
    try:
        with (
            WebRouter(router="data-driven", router_config=config) as ours,
            WebRouter(router="from-package", router_config=config) as theirs,
        ):
            for prompt in _prompts():
                a, b = ours.plan(prompt), theirs.plan(prompt)
                assert _plan(b) == _plan(a), prompt
    finally:
        unregister_router("from-package")
