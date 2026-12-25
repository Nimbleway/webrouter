"""A conformance kit for router plugins: run it in the plugin's own tests, with web-router as a test dependency.

Experimental. ``check_router_plugin(factory, config)`` builds the router with ``config`` as the factory's own
keyword arguments, checks its ``describe()``, and asks it a set of representative calls (:func:`sample_requests`):
search, extract, research and browse candidates, vendor modes, keyless tiers, budgets, each ``prefer``, a call's own
``optimize_for``, and a pinned tool. Every answer must be a decision web-router reads, of this wire schema, trying
only candidates it was offered. A failure raises ``AssertionError`` naming the case::

    from web_router.routing.plugin_testing import check_router_plugin
    from my_package.router import MyRouter

    def test_my_router_meets_the_web_router_contract():
        check_router_plugin(MyRouter, {"optimize_for": "cost"})
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from web_router.constants_router_plugins import CONFORMANCE_WHY_ATTEMPT, MSG_CONFORMANCE
from web_router.exceptions import WebRouterError
from web_router.routing.contract import Budget, Candidate, RouteDecision, RouteRequest
from web_router.routing.plugin_router import PluginRouter, plugin_router
from web_router.routing.wire import request_to_wire

_NAME = "plugin-under-test"
_DEADLINE_S = 1.0

_SEARCH = (
    Candidate(tool="search", provider="exa", est_cost_usd=0.005, est_latency_s=1.2),
    Candidate(tool="search", provider="exa", mode="exa-instant", est_cost_usd=0.005, est_latency_s=0.4),
    Candidate(tool="search", provider="tavily", est_cost_usd=0.008, est_latency_s=1.9),
    Candidate(tool="search", provider="you-mcp", measured=False),
)
_EXTRACT = (
    Candidate(tool="extract", provider="firecrawl", est_cost_usd=0.001, est_latency_s=3.0),
    Candidate(tool="extract", provider="jina", measured=False),
)
_RESEARCH = (
    Candidate(tool="research", provider="parallel", est_cost_usd=0.1, est_latency_s=60.0),
    Candidate(tool="research", provider="perplexity", est_cost_usd=None, est_latency_s=None),
)
_BROWSE = (Candidate(tool="browse", provider="browser-use", est_cost_usd=0.2, est_latency_s=90.0),)
_ANSWER = (Candidate(tool="answer", provider="perplexity", est_cost_usd=0.006, est_latency_s=2.5),)
_URL = "https://example.com/pricing"


def _request(prompt: str, candidates: tuple[Candidate, ...], **fields: Any) -> RouteRequest:
    return RouteRequest(prompt=prompt, candidates=candidates, deadline_s=_DEADLINE_S, **fields)


def _cases() -> dict[str, RouteRequest]:
    everything = (*_SEARCH, *_EXTRACT, *_RESEARCH, *_BROWSE, *_ANSWER)
    return {
        "a plain question, every method offered": _request("who won the 2022 world cup", everything),
        "a page to read": _request(f"summarize {_URL}", (*_EXTRACT, *_SEARCH), urls=(_URL,)),
        "a deep question under a cost cap": _request(
            "compare the battery chemistries EV makers use and why",
            (*_RESEARCH, *_SEARCH),
            budget=Budget(max_cost_usd=0.05),
        ),
        "a task in a browser under a strict time cap": _request(
            f"log in and download last month's invoice from {_URL}",
            (*_BROWSE, *_EXTRACT, *_SEARCH),
            urls=(_URL,),
            budget=Budget(time_limit_s=30.0, strict=True),
        ),
        "search pinned by the caller": _request("latest python release", _SEARCH, pinned_tool="search"),
        "prefer cheap": _request("weather in paris", _SEARCH, prefer="cheap"),
        "prefer fast": _request("weather in paris", _SEARCH, prefer="fast"),
        "prefer accurate": _request("weather in paris", (*_SEARCH, *_ANSWER), prefer="accurate"),
        "a call's own goal": _request("weather in paris", _SEARCH, optimize_for="speed"),
        "a call's goal turned off": _request("weather in paris", _SEARCH, optimize_for="balanced"),
        "one keyless candidate": _request("hello", (_SEARCH[-1],)),
    }


def sample_requests() -> dict[str, dict[str, Any]]:
    """The calls :func:`check_router_plugin` asks, by case, as the wire JSON a plugin's ``route()`` receives."""
    return {case: request_to_wire(req) for case, req in _cases().items()}


def check_router_plugin(
    factory: Callable[..., Any], config: Mapping[str, Any] | None = None
) -> dict[str, RouteDecision]:
    """Build ``factory(**config)`` as a plugin router and ask it every sample call; the decisions, by case.

    Raises:
        AssertionError: naming the case, for a plugin that fails to build, a ``describe()`` web-router refuses, a
            ``route()`` that raises or answers no decision of this wire schema, or one trying a candidate it was
            not offered.
    """
    try:
        router = plugin_router(_NAME, _NAME, factory, dict(config or {}))
    except WebRouterError as exc:
        raise AssertionError(MSG_CONFORMANCE.format(case="building it", why=exc)) from exc
    try:
        return {case: _asked(router, case, req) for case, req in _cases().items()}
    finally:
        router.close()


def _asked(router: PluginRouter, case: str, req: RouteRequest) -> RouteDecision:
    try:
        decision = router.route(req)
    except WebRouterError as exc:
        raise AssertionError(MSG_CONFORMANCE.format(case=case, why=exc)) from exc
    offered = {candidate.id for candidate in req.candidates}
    for attempt in decision.attempts or ():
        if attempt not in offered:
            raise AssertionError(MSG_CONFORMANCE.format(case=case, why=CONFORMANCE_WHY_ATTEMPT.format(attempt=attempt)))
    return decision
