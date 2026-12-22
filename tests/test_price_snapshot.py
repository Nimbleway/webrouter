"""Price snapshots: an override, cheaper or dearer, prices the estimate and the charge alike, at one version.

Offline: the fake Exa answers first, or fails over to the fake Tavily (:mod:`tests.attempts_helpers`).
"""

from __future__ import annotations

import math
from contextlib import ExitStack
from types import SimpleNamespace
from typing import Any

import pytest

from tests.attempts_helpers import CHAIN, fake_backends
from web_router import Budget, InvalidParameterError, Plan, SearchRequest, WebRouter, prices
from web_router.providers.exa import ExaProvider
from web_router.routing import Attempt, AttemptResult, PriceSnapshot, attempt_hooks, price_snapshot
from web_router.routing.ledger import Ledger
from web_router.routing.price_snapshot import list_version, snapshot_in_force

EXA = ("search", "exa", None)
LIST = prices.estimate("exa", "search")


def _charges(router: WebRouter, **kwargs: Any) -> list[AttemptResult]:
    results: list[AttemptResult] = []
    with attempt_hooks(on_result=results.append):
        router.search("q", **kwargs)
    return results


def test_with_no_snapshot_the_list_prices_the_call_at_its_version(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    (exa,) = _charges(WebRouter(provider_config=CHAIN))
    assert exa.charged_usd == LIST and exa.price_version == list_version()
    assert list_version().startswith("list-") and snapshot_in_force().overrides == {}


@pytest.mark.parametrize("override", [0.001, 0.05], ids=["cheaper", "dearer"])
def test_an_override_prices_the_estimate_and_the_charge(monkeypatch: pytest.MonkeyPatch, override: float) -> None:
    fake_backends(monkeypatch)
    router = WebRouter(provider_config=CHAIN)
    with price_snapshot(PriceSnapshot(version="v7", overrides={EXA: override})):
        estimate = router.estimate(SearchRequest(query="q"))
        (exa,) = _charges(router)
    assert estimate.expected_usd == exa.est_cost_usd == exa.charged_usd == override
    assert estimate.price_version == exa.price_version == "v7"


def test_a_dearer_override_skips_a_backend_the_list_would_fit(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch)
    router, budget = WebRouter(provider_config=CHAIN), Budget(max_cost_usd=0.02)
    with price_snapshot(PriceSnapshot(version="dear", overrides={EXA: 0.03})):
        estimate = router.estimate(SearchRequest(query="q"), budget=budget)
        results = _charges(router, budget=budget)
    assert [one.provider for one in estimate.candidates] == ["tavily"] == [one.provider for one in results]
    assert calls.exa == [] and len(calls.tavily) == 1


@pytest.mark.parametrize("planned", [False, True], ids=["search", "run"])
def test_an_edit_mid_call_changes_only_later_calls(monkeypatch: pytest.MonkeyPatch, planned: bool) -> None:
    fake_backends(monkeypatch, 500)  # Exa fails, so Tavily is admitted after the edit
    answer = ExaProvider(api_key="k")._client.request
    approved = {EXA: 0.002, ("search", "tavily", None): 0.003}
    edited = ExitStack()

    def edit(*args: Any, **kwargs: Any) -> Any:  # an operator puts new prices in force while the call runs
        approved[("search", "tavily", None)] = 0.9
        edited.enter_context(price_snapshot(PriceSnapshot(version="v2", overrides=approved)))
        return answer(*args, **kwargs)

    monkeypatch.setattr(ExaProvider, "_client", property(lambda self: SimpleNamespace(request=edit)))
    router = WebRouter(provider_config=CHAIN)
    results: list[AttemptResult] = []
    with (
        price_snapshot(PriceSnapshot(version="v1", overrides=approved)),
        attempt_hooks(on_result=results.append),
    ):
        response = router.run(Plan(prompt="q", tool="search", params={"query": "q"})) if planned else router.search("q")
        assert snapshot_in_force().version == "v2", "the edit is in force for what follows"
        later = router.estimate(SearchRequest(query="q"))
        edited.close()
    assert [(r.provider, r.charged_usd, r.price_version) for r in results] == [
        ("exa", 0.002, "v1"),
        ("tavily", 0.003, "v1"),
    ]
    assert response.cost_usd == 0.003, "the answer is priced by the call's own snapshot too"
    assert later.price_version == "v2" and later.candidates[1].est_cost_usd == 0.9


@pytest.mark.parametrize("hook", ["admit", "on_result"])
def test_a_call_a_hook_makes_in_its_own_block_is_priced_by_that_block(
    monkeypatch: pytest.MonkeyPatch, hook: str
) -> None:
    fake_backends(monkeypatch)
    router, nested = WebRouter(provider_config=CHAIN), list[float | None]()

    def check(_: object) -> bool:  # a hook that prices its own lookup by its own snapshot
        if not nested:
            nested.append(None)
            with price_snapshot(PriceSnapshot(version="v2", overrides={EXA: 0.9})):
                nested[0] = router.search("q", provider="exa").cost_usd
        return True

    with price_snapshot(PriceSnapshot(version="v1", overrides={EXA: 0.002})), attempt_hooks(**{hook: check}):
        outer = router.search("q", provider="exa")
    assert (outer.cost_usd, nested) == (0.002, [0.9])


def test_a_ledger_charges_by_the_snapshot_in_force_when_its_call_started() -> None:
    attempt = Attempt(tool="search", provider="exa", request=SearchRequest(query="q"))
    with price_snapshot(PriceSnapshot(version="start", overrides={EXA: 0.004})):
        ledger = Ledger(Budget())
    with price_snapshot(PriceSnapshot(version="later", overrides={EXA: 0.4})):
        assert ledger.admit(attempt)
    assert ledger.spent == 0.004 and ledger.snapshot.version == "start"


def test_the_overrides_are_copied_and_read_only() -> None:
    source = {EXA: 0.01}
    snapshot = PriceSnapshot(version="v", overrides=source)
    source[EXA] = 9.0
    assert snapshot.listed(*EXA) == 0.01
    with pytest.raises(TypeError):
        snapshot.overrides[EXA] = 1.0  # type: ignore[index]


def test_an_override_also_prices_a_mode_the_list_does_not() -> None:
    assert PriceSnapshot(overrides={("search", "exa", "nope"): 0.2}).listed("search", "exa", "nope") == 0.2
    assert PriceSnapshot().listed("search", "exa", "nope") is None


def test_provider_options_stay_unpriced_under_an_override(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    with price_snapshot(PriceSnapshot(overrides={EXA: 0.01})):
        estimate = WebRouter(provider_config=CHAIN).estimate(
            SearchRequest(query="q", provider_options={"type": "deep"}), provider="exa"
        )
    assert estimate.unpriced == ("search:exa",) and estimate.upper_bound_usd is None


@pytest.mark.parametrize(
    ("kwargs", "field"),
    [
        ({"version": ""}, "version"),
        ({"version": 3}, "version"),
        ({"overrides": {("search", "exa"): 0.1}}, "overrides"),
        ({"overrides": {("search", 1, None): 0.1}}, "overrides"),
        ({"overrides": {EXA: -0.1}}, "overrides"),
        ({"overrides": {EXA: math.nan}}, "overrides"),
        ({"overrides": {EXA: math.inf}}, "overrides"),
        ({"overrides": {EXA: True}}, "overrides"),
        ({"overrides": {EXA: "0.1"}}, "overrides"),
        ({"overrides": {EXA: 10**400}}, "overrides"),
    ],
)
def test_a_bad_snapshot_is_refused(kwargs: dict[str, Any], field: str) -> None:
    with pytest.raises(InvalidParameterError) as caught:
        PriceSnapshot(**kwargs)
    assert caught.value.field == field


def test_a_budgets_effort_pick_ranks_by_the_overrides_in_force() -> None:
    from web_router.routing.params import _cheapest_key

    dearer = PriceSnapshot(version="v9", overrides={("research", "parallel", "low"): 0.9})
    with price_snapshot(dearer):
        assert _cheapest_key("parallel", "low")[1] == 0.9
    assert _cheapest_key("parallel", "low")[1] == prices.estimate("parallel", "research", "low")


def test_a_result_built_by_hand_needs_no_price_version() -> None:
    result = AttemptResult(
        id="search:exa",
        tool="search",
        provider="exa",
        mode=None,
        charged_usd=0,
        est_cost_usd=None,
        seconds=0,
        error=None,
    )
    assert result.price_version is None
