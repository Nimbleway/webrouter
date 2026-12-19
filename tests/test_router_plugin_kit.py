"""The conformance kit plugins run in their own tests, and the data-driven router passing it behind the wire."""

from __future__ import annotations

from typing import Any

import pytest

from tests.routing_plugin_helpers import Tiny, WireDataDriven, entry, installed_fixture  # noqa: F401  (fixture)
from web_router import WebRouter
from web_router.routing.data_driven import DataDrivenRouter
from web_router.routing.plugin_router import PluginRouter
from web_router.routing.plugin_testing import _cases, check_router_plugin, sample_requests
from web_router.routing.wire import decision_from_wire, decision_to_wire


def test_a_conforming_plugin_answers_every_case() -> None:
    decisions = check_router_plugin(Tiny, {"version": "0.1.0"})
    assert set(decisions) == set(sample_requests()) and len(decisions) >= 9
    assert all(decision.reason == "tiny" for decision in decisions.values())


@pytest.mark.parametrize("version", ["0.1.0", ""])
def test_the_kit_closes_the_router_it_built_pass_or_fail(version: str) -> None:
    built: list[Tiny] = []

    def factory() -> Tiny:
        built.append(Tiny(version="0.1.0", first="search" if version else "scrape"))
        return built[-1]

    if version:
        check_router_plugin(factory)
    else:
        with pytest.raises(AssertionError):
            check_router_plugin(factory)
    assert built[0].closed == 1


def test_the_sample_requests_are_wire_json_covering_each_method_and_field() -> None:
    requests = sample_requests().values()
    assert all(req["schema"] == 1 for req in requests)
    tools = {c["tool"] for req in requests for c in req["candidates"]}
    assert tools == {"search", "extract", "research", "browse", "answer"}
    assert {"budget", "prefer", "pinned_tool", "urls"} <= {key for req in requests for key in req}
    assert any(c.get("measured") is False for req in requests for c in req["candidates"])
    assert any("mode" in c for req in requests for c in req["candidates"])


class Strays(Tiny):
    def route(self, request: dict[str, Any]) -> dict[str, Any]:
        return {"schema": 1, "attempts": ["search:nobody"]}


def test_a_plugin_trying_a_candidate_it_was_not_offered_fails_naming_the_case() -> None:
    with pytest.raises(AssertionError, match=r"a plain question.*'search:nobody'"):
        check_router_plugin(Strays)


def test_a_plugin_that_does_not_build_fails_at_building_it() -> None:
    with pytest.raises(AssertionError, match=r"building it.*gives no version"):
        check_router_plugin(Tiny, {"version": ""})


def test_a_plugin_that_raises_fails_naming_the_case() -> None:
    class Raises(Tiny):
        def route(self, request: dict[str, Any]) -> dict[str, Any]:
            raise KeyError("candidates")

    with pytest.raises(AssertionError, match=r"a plain question.*raised KeyError"):
        check_router_plugin(Raises)


@pytest.mark.parametrize("config", [{}, {"browse": True}, {"prefer": "cheap"}, {"prefer": "accurate"}])
def test_the_data_driven_router_decides_the_same_behind_the_wire(config: dict[str, Any]) -> None:
    """Everything the data-driven router reads is on the wire: as a plugin it decides as it does in process."""
    through_wire = check_router_plugin(WireDataDriven, config)
    in_process = DataDrivenRouter(**config)
    for case, req in _cases().items():
        assert through_wire[case] == _as_read(in_process.route(req)), case


def _as_read(decision: Any) -> Any:
    """``decision`` as web-router reads it back from the wire: its sequences as lists."""
    return decision_from_wire(decision_to_wire(decision))


def test_the_data_driven_router_describes_its_measured_costs_as_it_declares_them() -> None:
    adapted = PluginRouter("data-driven", WireDataDriven())
    native = DataDrivenRouter()
    assert dict(adapted.measured_costs) == native.measured_costs  # type: ignore[attr-defined]
    assert {k: tuple(v) for k, v in adapted.extra_modes.items()} == {  # type: ignore[attr-defined]
        k: tuple(v) for k, v in native.extra_modes.items()
    }


@pytest.mark.parametrize(
    "prompt",
    ["who won the 2022 world cup", "summarize https://example.com/pricing", "compare EV battery chemistries in depth"],
)
def test_a_plan_is_the_same_from_the_built_in_and_the_plugin(prompt: str, installed: list[Any]) -> None:
    installed.append(entry("data-driven-plugin", "tests.routing_plugin_helpers:WireDataDriven"))
    with WebRouter(router="data-driven") as built_in, WebRouter(router="data-driven-plugin") as plugin:
        ours, theirs = built_in.plan(prompt), plugin.plan(prompt)
    assert (theirs.tool, theirs.decision.merged, theirs.decision.reason) == (
        ours.tool,
        ours.decision.merged,
        ours.decision.reason,
    )
