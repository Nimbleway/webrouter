"""What a flat ``unpriced`` estimate counts: once per attempt the budget admits, whatever the request holds."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from tests.budget.conftest import Chain, Table
from tests.routing_helpers import MEMBERS
from web_router import Budget, SharedBudget, SpendEntry, WebRouter
from web_router.constants_cost import COST_ESTIMATED
from web_router.providers.max import MaxExtractProvider
from web_router.routing.attempt_hooks import AttemptResult, attempt_hooks

URLS = [f"https://{n}.test" for n in range(10)]


@pytest.mark.parametrize("tool", ["extract"], indirect=True)
@pytest.mark.parametrize(("listed", "one", "ten"), [(None, 0.004, 0.004), (0.008, 0.008, 0.08)])
def test_a_flat_estimate_counts_once_per_attempt_where_a_list_price_counts_each_url(
    chain: Chain, priced: Table, listed: float | None, one: float, ten: float
) -> None:
    priced.update(first=(listed, None))
    spent = []
    for urls in (URLS[:1], URLS):
        with SharedBudget(Budget(max_cost_usd=0.1, unpriced=0.004)) as shared:
            WebRouter().extract(urls, provider="first")
        spent.append(shared.status().spent_usd)
    assert spent == pytest.approx([one, ten])


@pytest.mark.parametrize("tool", ["extract"], indirect=True)
def test_a_raced_extract_counts_the_flat_estimate_once_for_the_race(chain: Chain, priced: Table) -> None:
    racing: Any = MaxExtractProvider(chain=[(name, {}) for name in MEMBERS[:2]])
    chain.sleeps.update(first=0.05, second=0.05)  # both start before either answers
    results: list[AttemptResult] = []
    with SharedBudget(Budget(max_cost_usd=0.01, unpriced=0.004)) as shared, attempt_hooks(on_result=results.append):
        WebRouter().extract(URLS, provider=racing)
    assert set(chain.called) == set(MEMBERS[:2])
    assert shared.status().spent_usd == pytest.approx(0.004)
    reports = {(r.provider, r.est_cost_usd, r.charged_usd) for r in results}
    assert reports == {("first", None, 0.0), ("second", None, 0.0)}


@pytest.mark.parametrize("tool", ["search"], indirect=True)
@pytest.mark.parametrize(
    ("listed", "flat", "cost", "source"), [(None, 0.004, None, None), (0.004, None, 0.004, COST_ESTIMATED)]
)
def test_a_flat_estimate_counts_against_the_budget_while_the_response_stays_unpriced(
    chain: Chain, priced: Table, listed: float | None, flat: float | None, cost: float | None, source: str | None
) -> None:
    priced.update(first=(listed, None))
    entries: list[SpendEntry] = []
    router = WebRouter()
    router.log_spend(SimpleNamespace(record=entries.append))
    results: list[AttemptResult] = []
    with SharedBudget(Budget(max_cost_usd=1.0, unpriced=flat)) as shared, attempt_hooks(on_result=results.append):
        response = router.search("q", provider=chain.auto())
    assert (shared.status().spent_usd, response.decision.estimated_cost_usd) == (pytest.approx(0.004), 0.004)
    assert (response.cost_usd, response.cost_source) == (cost, source)
    assert [(e.cost_usd, e.cost_source, e.call_estimate_usd) for e in entries] == [(cost, source, 0.004)]
    assert [(r.est_cost_usd, r.charged_usd) for r in results] == [(0.004, 0.004)]
