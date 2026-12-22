"""A budget's ``unpriced`` policy: what an attempt with no known price counts as, wherever a fit is judged."""

from __future__ import annotations

import math
from typing import Any

import jsonschema
import pytest

from tests.budget.conftest import Chain, Table, acall, call
from tests.conftest import FakeProvider
from web_router import Budget, BudgetExceededError, DecisionHop, SharedBudget, WebRouter
from web_router.constants_budget import SKIP_OVER_COST, SKIP_PRICE_DENIED, SKIP_PRICE_UNKNOWN
from web_router.constants_candidates import MSG_DROPPED_DENIED
from web_router.constants_cost import COST_REPORTED
from web_router.exceptions_typed import InvalidParameterError
from web_router.routing.attempts import Attempt
from web_router.routing.candidates_priced import over_budget
from web_router.routing.contract import RouteRequest
from web_router.routing.ledger import Ledger
from web_router.routing.pricing import attempt_cost, fit_reason
from web_router.routing.wire import WireError, request_from_wire, request_to_wire
from web_router.routing.wire_schema import request_schema
from web_router.types import SearchRequest

UNPRICED = {
    "20 results": Attempt(tool="search", provider="exa", request=SearchRequest(query="q", max_results=20)),
    "high effort": Attempt(tool="search", provider="nimble", request=SearchRequest(query="q", effort="high")),
    "provider_options": Attempt(
        tool="search", provider="brave", request=SearchRequest(query="q", provider_options={"x": 1})
    ),
}
"""Requests to backends the price list prices, each made unpriced by one of its own options."""


@pytest.mark.parametrize("value", ["flat", -0.01, math.nan, True, [0.01]])
def test_a_budget_refuses_an_unpriced_policy_that_is_none_of_its_forms(value: object) -> None:
    with pytest.raises(InvalidParameterError, match="unpriced"):
        Budget(unpriced=value)  # type: ignore[arg-type]


def test_an_unmetered_policy_is_refused_beside_a_cost_cap() -> None:
    assert Budget(unpriced="unmetered", time_limit_s=5).unpriced == "unmetered"
    with pytest.raises(InvalidParameterError, match="unmetered"):
        Budget(max_cost_usd=1.0, unpriced="unmetered")


@pytest.mark.parametrize("attempt", UNPRICED.values(), ids=UNPRICED)
def test_an_option_that_unprices_a_request_is_denied_or_held_at_the_flat_estimate(attempt: Attempt) -> None:
    assert attempt_cost(attempt) is None
    denied = Ledger(Budget(unpriced="deny"))
    assert not denied.admit(attempt)
    assert denied.skipped == {attempt.id: SKIP_PRICE_DENIED}
    assert over_budget(None, None, Budget(unpriced="deny")) == MSG_DROPPED_DENIED
    assert "denies unpriced" in (fit_reason(attempt, Budget(unpriced="deny"), "it") or "")
    flat = Ledger(Budget(max_cost_usd=0.01, unpriced=0.004))
    assert flat.admit(attempt) and flat.spent == 0.004
    assert fit_reason(attempt, Budget(max_cost_usd=0.01, unpriced=0.004), "it") is None
    assert fit_reason(attempt, Budget(max_cost_usd=0.003, unpriced=0.004), "it") is not None
    assert over_budget(None, None, Budget(max_cost_usd=0.01, unpriced=0.004)) is None
    assert over_budget(None, None, Budget(max_cost_usd=0.003, unpriced=0.004)) is not None


def test_a_deny_policy_lets_a_priced_request_fit() -> None:
    priced = Attempt(tool="search", provider="brave", request=SearchRequest(query="q"))
    assert fit_reason(priced, Budget(unpriced="deny"), "it") is None
    assert over_budget(0.005, None, Budget(unpriced="deny")) is None


@pytest.mark.parametrize("policy", [None, "unmetered"])
def test_with_no_cost_cap_the_default_and_unmetered_run_an_unknown_price(policy: str | None) -> None:
    ledger = Ledger(Budget(unpriced=policy))  # type: ignore[arg-type]
    assert ledger.admit(UNPRICED["20 results"]) and ledger.spent == 0.0


def test_an_entirely_unpriced_denied_chain_dispatches_nothing(chain: Chain, priced: Table) -> None:
    with pytest.raises(BudgetExceededError) as raised:
        call(chain, Budget(unpriced="deny"))
    assert chain.called == []
    assert set(raised.value.skipped.values()) == {SKIP_PRICE_DENIED}


def test_a_denied_unknown_price_is_skipped_and_the_next_priced_member_runs(chain: Chain, priced: Table) -> None:
    priced.update(second=(0.001, None))
    response = call(chain, Budget(unpriced="deny"))
    assert chain.called == ["second"]
    assert response.decision.hops == [DecisionHop(id=f"{chain.tool.name}:first", error=SKIP_PRICE_DENIED)]


async def test_an_async_call_skips_a_denied_unknown_price_as_a_sync_one_does(chain: Chain, priced: Table) -> None:
    priced.update(second=(0.001, None))
    assert (await acall(chain, Budget(unpriced="deny"))).provider == "second"


def test_under_a_cost_cap_a_flat_estimate_runs_an_unknown_price_and_is_charged(chain: Chain, priced: Table) -> None:
    priced.update(first=(0.008, None))  # second and third are unpriced
    response = call(chain, Budget(max_cost_usd=0.01, unpriced=0.004))
    assert chain.called == ["first"]
    assert response.decision.estimated_cost_usd == 0.008
    chain.called.clear()
    priced.update(first=(0.02, None))
    response = call(chain, Budget(max_cost_usd=0.01, unpriced=0.004))
    assert chain.called == ["second"] and response.decision.estimated_cost_usd == 0.004
    with pytest.raises(BudgetExceededError) as raised:
        call(chain, Budget(max_cost_usd=0.003, unpriced=0.004))
    assert raised.value.skipped[f"{chain.tool.name}:second"] == SKIP_OVER_COST.format(cost="$0.004", left="$0.003")
    assert chain.called == ["second"]


@pytest.mark.parametrize("tool", ["search"], indirect=True)
@pytest.mark.parametrize("shared", [None, 0.01])
def test_a_shared_budget_with_a_cost_cap_refuses_an_unmetered_call(
    chain: Chain, priced: Table, shared: float | None
) -> None:
    with SharedBudget(Budget(max_cost_usd=1.0, unpriced=shared)), pytest.raises(InvalidParameterError):
        call(chain, Budget(unpriced="unmetered"))
    assert chain.called == []


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_a_shared_budgets_flat_estimate_holds_the_calls_inside_it(chain: Chain, priced: Table) -> None:
    with SharedBudget(Budget(max_cost_usd=0.01, unpriced=0.004)) as shared:
        call(chain, None)
    assert chain.called == ["first"] and shared.status().spent_usd == pytest.approx(0.004)


@pytest.mark.parametrize("tool", ["search"], indirect=True)
@pytest.mark.parametrize(
    ("shared", "own", "skip"),
    [
        (Budget(unpriced="deny"), Budget(unpriced=0.0), SKIP_PRICE_DENIED),
        (Budget(max_cost_usd=1.0), Budget(unpriced=0.0), SKIP_PRICE_UNKNOWN),
        (Budget(max_cost_usd=1.0, unpriced=0.004), Budget(max_cost_usd=0.01), SKIP_PRICE_UNKNOWN),
    ],
    ids=["shared-deny", "shared-cap", "own-cap"],
)
def test_a_flat_estimate_never_loosens_a_capped_or_denying_budget_in_the_chain(
    chain: Chain, priced: Table, shared: Budget, own: Budget, skip: str
) -> None:
    with SharedBudget(shared), pytest.raises(BudgetExceededError) as raised:
        call(chain, own)
    assert chain.called == [] and set(raised.value.skipped.values()) == {skip}


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_the_highest_flat_estimate_in_the_chain_is_the_one_charged(chain: Chain, priced: Table) -> None:
    with SharedBudget(Budget(max_cost_usd=0.01, unpriced=0.004)) as shared:
        call(chain, Budget(unpriced=0.002))
    assert chain.called == ["first"] and shared.status().spent_usd == pytest.approx(0.004)


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_an_uncapped_shared_budget_keeps_the_calls_flat_estimate(chain: Chain, priced: Table) -> None:
    with SharedBudget(Budget()):
        call(chain, Budget(max_cost_usd=0.01, unpriced=0.004))
    assert chain.called == ["first"]


def test_a_nested_call_on_another_router_reserves_the_shared_flat_estimate(registered: Any, priced: Table) -> None:
    def wrapper(self: Any, search: SearchRequest) -> Any:
        WebRouter().search("inner", provider="inner")  # unpriced, made on the wrapper's behalf
        return FakeProvider._respond(self, search)

    registered("wrapper", _search=wrapper)
    registered("inner")
    priced.update(wrapper=(0.02, None))
    router = WebRouter()
    with router.budget(Budget(max_cost_usd=1.0, unpriced=0.01)) as shared:
        router.search("q", provider="wrapper")
    assert shared.status().spent_usd == pytest.approx(0.03)


@pytest.mark.parametrize("tool", ["search"], indirect=True)
@pytest.mark.parametrize(
    ("shared", "own"),
    [(Budget(), Budget(unpriced="unmetered")), (Budget(max_cost_usd=1.0, unpriced=0.004), None)],
    ids=["unmetered", "flat"],
)
def test_a_cost_the_backend_reports_is_recorded_unmetered_and_replaces_a_flat_estimate(
    chain: Chain, priced: Table, monkeypatch: pytest.MonkeyPatch, shared: Budget, own: Budget | None
) -> None:
    real = chain.tool.fake.search

    def reported(self: object, *args: object) -> Any:
        return real(self, *args).model_copy(update={"cost_usd": 0.0012, "cost_source": COST_REPORTED})

    monkeypatch.setattr(chain.tool.fake, "search", reported)
    with SharedBudget(shared) as pool:
        response = call(chain, own)
    assert (response.cost_usd, pool.status().spent_usd) == (0.0012, pytest.approx(0.0012))


@pytest.mark.parametrize(("cap", "valid"), [(None, True), (1.0, False)])
def test_the_wire_schema_refuses_unmetered_beside_a_cost_cap_as_the_budget_does(cap: float | None, valid: bool) -> None:
    wire = request_to_wire(RouteRequest(prompt="q", candidates=(), deadline_s=1.0, budget=Budget(unpriced="unmetered")))
    wire["budget"]["max_cost_usd"] = cap
    assert jsonschema.Draft202012Validator(request_schema()).is_valid(wire) is valid
    if not valid:
        with pytest.raises(WireError):
            request_from_wire(wire)
