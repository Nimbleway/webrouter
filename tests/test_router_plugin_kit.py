"""The conformance kit plugins run in their own tests."""

from __future__ import annotations

from typing import Any

import pytest

from tests.routing_plugin_helpers import Tiny
from web_router.routing.plugin_testing import check_router_plugin, sample_requests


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
