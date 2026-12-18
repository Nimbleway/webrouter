"""Attempt hooks under a router: a refused candidate is never offered, never sent, and named nowhere.

Offline: Exa's API and Tavily are faked (:mod:`tests.attempts_helpers`); nothing is sent.
"""

from __future__ import annotations

import pytest

from tests.attempts_helpers import CHAIN, DEEP, INSTANT, TAVILY, fake_backends, routed
from tests.candidates_helpers import Shown
from web_router import AllProvidersFailedError, AsyncWebRouter, Budget, RouteDecision, WebRouter
from web_router.routing import Attempt, AttemptResult, attempt_hooks


def _no_tavily(attempt: Attempt) -> bool:
    return attempt.provider != "tavily"


def _no_deep(attempt: Attempt) -> bool:
    return attempt.mode != "exa-deep"


def _shown(*attempts: str) -> Shown:
    return Shown(RouteDecision(attempts=list(attempts)), route_modes=True)


def test_the_router_is_offered_only_what_is_admitted(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    shown = _shown(INSTANT)
    with WebRouter(provider_config=CHAIN, router=shown) as wr:
        wr.search("q")
        everything = shown.ids
        with attempt_hooks(admit=_no_tavily):
            wr.search("q")
        without = shown.ids
    assert TAVILY in everything and DEEP in everything
    assert without == [cid for cid in everything if not cid.startswith(TAVILY)]


def test_a_refused_mode_is_not_offered_and_the_others_are(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    shown = _shown(INSTANT)
    with WebRouter(provider_config=CHAIN, router=shown) as wr, attempt_hooks(admit=_no_deep):
        wr.search("q")
    assert DEEP not in shown.ids and INSTANT in shown.ids and TAVILY in shown.ids


def test_a_refused_candidate_the_router_names_is_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch, 500)
    results: list[AttemptResult] = []
    hooks = attempt_hooks(admit=_no_tavily, on_result=results.append)
    with routed(INSTANT, TAVILY) as wr, hooks, pytest.raises(AllProvidersFailedError) as caught:
        wr.search("q")
    assert calls.tavily == [] and calls.exa == ["instant"]
    assert "tavily" not in str(caught.value) and [r.id for r in results] == [INSTANT]


def test_the_appended_fallback_is_checked_before_it_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch, 500, 500)
    with routed(INSTANT) as wr, attempt_hooks(admit=_no_tavily), pytest.raises(AllProvidersFailedError):
        wr.search("q")
    assert calls.tavily == [], "the chain's members the router left out are appended, and still checked"


def test_the_calls_record_names_no_refused_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch, 422)
    with routed(INSTANT, DEEP) as wr, attempt_hooks(admit=_no_tavily):
        response = wr.search("q", budget=Budget(max_cost_usd=1.0))
    assert response.provider == "exa" and response.decision is not None
    assert "tavily" not in repr(response.decision)


async def test_the_async_router_is_offered_only_what_is_admitted(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch, 500)
    shown = _shown(INSTANT, TAVILY)
    async with AsyncWebRouter(provider_config=CHAIN, router=shown) as wr:
        with attempt_hooks(admit=_no_tavily), pytest.raises(AllProvidersFailedError):
            await wr.search("q")
    assert calls.tavily == [] and shown.ids and not any(cid.startswith(TAVILY) for cid in shown.ids)


def test_admitting_everything_routes_as_no_hooks_do(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    shown = _shown(INSTANT)
    with WebRouter(provider_config=CHAIN, router=shown) as wr:
        wr.search("q")
        with attempt_hooks(admit=lambda attempt: True):
            wr.search("q")
    plain, hooked = shown.reqs
    assert hooked == plain, "the same candidates, prices and order"


def test_the_cost_order_a_router_leaves_holds_no_refused_member(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch, 500)
    shown = Shown(RouteDecision(), route_modes=True)
    router = WebRouter(provider_config=CHAIN, router=shown)
    with router as wr, attempt_hooks(admit=_no_tavily), pytest.raises(AllProvidersFailedError) as caught:
        wr.search("q", budget=Budget(max_cost_usd=1.0))
    assert calls.tavily == [] and "tavily" not in str(caught.value) and "tavily" not in caught.value.failures


def test_a_refused_member_with_no_key_is_not_named_either(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    config = {"auto": {"chain": {"search": ["exa", "tavily", "brave"]}}}
    with WebRouter(provider_config=config, router=_shown(INSTANT)) as wr:
        plain = wr.search("q", budget=Budget(max_cost_usd=1.0)).decision
        with attempt_hooks(admit=lambda attempt: attempt.provider != "brave"):
            hooked = wr.search("q", budget=Budget(max_cost_usd=1.0)).decision
    assert plain is not None and "search:brave" in (plain.dropped or {}), "named when no hook refuses it"
    assert hooked is not None and "brave" not in repr(hooked)


def test_a_refused_id_the_router_asks_for_is_not_noted_as_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    with routed(TAVILY, DEEP, INSTANT) as wr, attempt_hooks(admit=lambda a: _no_tavily(a) and _no_deep(a)):
        response = wr.search("q", budget=Budget(max_cost_usd=1.0))
    assert response.provider == "exa" and response.decision is not None
    named = [*(response.decision.offered or ()), *(response.decision.ignored or {})]
    assert "tavily" not in repr(response.decision) and DEEP not in named


def test_an_unknown_id_is_still_noted_with_no_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    with routed("search:nobody", INSTANT) as wr:
        response = wr.search("q", budget=Budget(max_cost_usd=1.0))
    assert response.decision is not None and "search:nobody" in (response.decision.ignored or {})


def test_a_routed_call_with_no_budget_keeps_its_record(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch, 500, 500)
    with routed(INSTANT) as wr:
        plain = wr.search("q").decision
        with attempt_hooks(admit=lambda attempt: True):
            hooked = wr.search("q").decision
    assert plain is not None and hooked is not None
    assert [a.id for a in hooked.attempts or ()] == [a.id for a in plain.attempts or ()] == [INSTANT, TAVILY]
    assert (hooked.merged, hooked.offered, hooked.hops) == (plain.merged, plain.offered, plain.hops)


def test_an_unknown_id_is_still_noted_under_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    with routed("search:nobody", INSTANT) as wr, attempt_hooks(on_result=lambda result: None):
        response = wr.search("q", budget=Budget(max_cost_usd=1.0))
    assert response.decision is not None and "search:nobody" in (response.decision.ignored or {})


def test_a_refusal_hides_its_id_in_that_call_only(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    exa_only = {"auto": {"chain": {"search": ["exa"]}}}
    with attempt_hooks(admit=lambda attempt: attempt.provider != "tavily" or attempt.request.query != "secret"):
        with routed(TAVILY, INSTANT) as wr:
            refused = wr.search("secret", budget=Budget(max_cost_usd=1.0)).decision
        with WebRouter(provider_config=exa_only, router=_shown(TAVILY, INSTANT)) as wr:
            later = wr.search("q", budget=Budget(max_cost_usd=1.0)).decision
    assert refused is not None and TAVILY not in (refused.ignored or {})
    assert later is not None and TAVILY in (later.ignored or {}), "not a candidate here, and no refusal of this call's"
