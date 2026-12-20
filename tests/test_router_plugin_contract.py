"""A router plugin held to the contract: ``describe()`` checked as a router's attributes are, ``route()``'s failures
recorded as a router service's are, and its declared extras reaching the call."""

from __future__ import annotations

from typing import Any

import pytest

from tests.routing_plugin_helpers import Tiny
from web_router import RouteRequest, WebRouter, register_router, unregister_router
from web_router.exceptions import ConfigurationError, RouterError
from web_router.routing.contract import Candidate
from web_router.routing.plugin_router import PluginRouter, RouterPluginError, plugin_router

NAME = "contract-plugin"


def _attached(plugin: object, **kwargs: Any) -> WebRouter:
    register_router(NAME, lambda **config: PluginRouter(NAME, plugin))
    try:
        return WebRouter(router=NAME, **kwargs)
    finally:
        unregister_router(NAME)


class Answers(Tiny):
    """A plugin that answers ``reply``, or raises it when it is an exception."""

    def __init__(self, reply: Any, **extras: Any) -> None:
        super().__init__(**extras)
        self.reply = reply

    def route(self, request: dict[str, Any]) -> Any:
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.mark.parametrize(
    ("description", "match"),
    [
        ({"schema": 2, "version": "1"}, "speaks wire schema 2; this web-router speaks schema 1"),
        ({"version": "1"}, "names no wire schema"),
        ({"schema": True, "version": "1"}, "names no wire schema"),
        ({"schema": 1}, "gives no version"),
        ({"schema": 1, "version": "1", "route_tools": ["scrape"]}, "route_tools attribute"),
        ({"schema": 1, "version": "1", "route_modes": "yes"}, "route_modes attribute"),
        ({"schema": 1, "version": "1", "extra_modes": {"exa": "exa-instant"}}, "extra_modes attribute"),
        ({"schema": 1, "version": "1", "timeout_s": -1}, "timeout_s must be a positive"),
        ({"schema": 1, "version": "1", "measured_costs": {"browse": 1}}, r"not a list .* such as \{'method'"),
        ({"schema": 1, "version": "1", "measured_costs": [{"method": "browse"}]}, "measured_costs that is not a list"),
        (
            {"schema": 1, "version": "1", "measured_costs": [{"method": [], "provider": "p", "mode": None, "usd": 1}]},
            "measured_costs that is not a list",
        ),
        (
            {
                "schema": 1,
                "version": "1",
                "measured_costs": [{"method": "browse", "provider": "p", "mode": None, "usd": -1}],
            },
            "measured_costs attribute",
        ),
        (
            {
                "schema": 1,
                "version": "1",
                "measured_costs": [{"method": "browse", "provider": "p", "mode": None, "usd": u} for u in (1, 2)],
            },
            "two rows for",
        ),
        ([], "answered something other than a JSON object"),
    ],
)
def test_a_describe_web_router_refuses_is_a_configuration_error(description: Any, match: str) -> None:
    plugin = Tiny()
    plugin.describe = lambda: description  # type: ignore[method-assign]
    with pytest.raises(ConfigurationError, match=match):
        PluginRouter(NAME, plugin)


def test_a_describe_that_raises_is_named_by_type() -> None:
    plugin = Tiny()
    plugin.describe = lambda: 1 / 0  # type: ignore[method-assign]
    with pytest.raises(ConfigurationError, match="raised ZeroDivisionError"):
        PluginRouter(NAME, plugin)


def test_an_object_without_route_and_describe_is_refused() -> None:
    with pytest.raises(ConfigurationError, match="has no route"):
        plugin_router(NAME, "pkg 1.0", lambda **config: object(), {})


def test_the_declared_extras_become_the_routers_attributes_and_reach_the_call() -> None:
    costs = [{"method": "browse", "provider": "browser-use", "mode": None, "usd": 0.25}]
    plugin = Tiny(
        route_tools=["search", "extract"], measured_costs=costs, extra_modes={"exa": ["exa-instant"]}, timeout_s=0.5
    )
    with _attached(plugin) as wr:
        assert wr._route_tools == {"search", "extract"}
        assert dict(wr._measured_costs) == {("browse", "browser-use", None): 0.25}
        assert wr._extra_modes == {"exa": ("exa-instant",)}
        assert wr._router is not None and wr._router.timeout_s == 0.5


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (RuntimeError("the prompt was secret"), "router_error"),
        ({"schema": 2, "tools": ["search"]}, "router_error"),
        ({"tools": ["search"]}, "router_invalid"),
        ({"schema": 1, "tools": "search"}, "router_invalid"),
        ({"schema": 1, "tools": {"search"}}, "router_invalid"),
        (None, "router_invalid"),
    ],
)
def test_a_failing_route_leaves_the_call_on_the_static_order_or_raises(reply: Any, code: str) -> None:
    with _attached(Answers(reply)) as wr:
        plan = wr.plan("who won the 2022 world cup")
    assert plan.tool == "search" and plan.decision.reason == code
    with _attached(Answers(reply), fail_on_router_error=True) as strict, pytest.raises(RouterError) as raised:
        strict.plan("who won the 2022 world cup")
    assert raised.value.code == code and isinstance(raised.value.__cause__, RouterPluginError)
    assert "secret" not in str(raised.value.__cause__)


@pytest.mark.parametrize("prefer", ["cheap", None])
def test_the_plugin_is_shown_prefer_when_the_request_sets_one(prefer: Any) -> None:
    plugin = Tiny()
    request = RouteRequest(
        prompt="weather in paris", candidates=(Candidate(tool="search", provider="exa"),), deadline_s=1.0, prefer=prefer
    )
    PluginRouter(NAME, plugin).route(request)
    assert plugin.seen[-1].get("prefer", "left out") == (prefer or "left out")
