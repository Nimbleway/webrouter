"""``estimate()`` prices a plan in the order ``run()`` runs it: ``auto``'s own when it names none, even under a cost
cap, and with every vendor mode it names, and only those, whatever the router's mode settings.

Offline: the fake Exa and Tavily of :mod:`tests.attempts_helpers` answer.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.attempts_helpers import CHAIN, INSTANT, TAVILY, fake_backends
from tests.candidates_helpers import Shown
from web_router import Budget, Plan, SearchRequest, WebRouter
from web_router.routing import Attempt, AttemptResult, Deny, PriceSnapshot, attempt_hooks, price_snapshot

DEARER_FIRST = {("search", "tavily", None): 0.004, ("search", "exa", None): 0.001}  # tavily leads the default chain


def _plan(**providers: Any) -> Plan:
    return Plan(prompt="q", tool="search", params={"query": "q"}, providers=providers)


def test_a_plan_with_no_order_is_estimated_in_autos_order_under_a_cost_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    wr, cap, results = WebRouter(), Budget(max_cost_usd=0.01), list[AttemptResult]()
    with price_snapshot(PriceSnapshot(version="v", overrides=DEARER_FIRST)):
        typed = wr.estimate(SearchRequest(query="q"), budget=cap)
        planned = wr.estimate(_plan(), budget=cap)
        with attempt_hooks(on_result=results.append):
            wr.run(_plan(), budget=cap)
    assert typed.candidates[0].id == "search:exa", "a typed call under a cap tries the cheapest first"
    assert planned.candidates[0].id == results[0].id == TAVILY and planned.expected_usd == 0.004


def test_a_plan_naming_a_vendor_mode_estimates_that_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    wr, plan, results = WebRouter(provider_config=CHAIN), _plan(search=["exa:exa-instant", "tavily"]), []
    estimate = wr.estimate(plan)
    with attempt_hooks(on_result=results.append):
        wr.run(plan)
    assert [one.id for one in estimate.candidates][:1] == [results[0].id] == [INSTANT]
    assert [one.id for one in estimate.candidates] == [INSTANT, TAVILY]


@pytest.mark.parametrize(
    "settings",
    [{"route_modes": True}, {"router": Shown(route_modes=True, extra_modes={"exa": ["exa-instant"]})}],
    ids=["route_modes", "extra_modes"],
)
def test_a_plan_estimate_asks_the_hooks_only_about_the_attempts_it_names(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, Any]
) -> None:
    fake_backends(monkeypatch)
    wr, seen = WebRouter(provider_config=CHAIN, **settings), list[str]()
    with attempt_hooks(admit=lambda attempt: seen.append(attempt.id) or True):
        estimate = wr.estimate(_plan(search=["exa", "tavily"]))
    assert seen == [one.id for one in estimate.candidates] == ["search:exa", TAVILY]


def test_a_hook_denying_a_backend_the_plan_leaves_out_never_stops_its_estimate(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    wr, plan, seen = WebRouter(provider_config=CHAIN), _plan(search=["exa"]), list[str]()

    def admit(attempt: Attempt) -> bool | Deny:
        seen.append(attempt.id)
        return Deny("not this one") if attempt.provider == "tavily" else True

    with attempt_hooks(admit=admit):
        estimate = wr.estimate(plan)
        wr.run(plan)
    assert [one.id for one in estimate.candidates] == ["search:exa"] and set(seen) == {"search:exa"}


@pytest.mark.parametrize("order", [[], ["jina"]], ids=["empty", "no_member"])
def test_a_plan_whose_order_names_no_member_estimates_nothing(
    monkeypatch: pytest.MonkeyPatch, order: list[str]
) -> None:
    fake_backends(monkeypatch)
    assert WebRouter(provider_config=CHAIN).estimate(_plan(search=order)).candidates == ()
