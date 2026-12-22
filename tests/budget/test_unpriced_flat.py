"""What a flat ``unpriced`` estimate counts: once per attempt the budget admits, whatever the request holds."""

from __future__ import annotations

from typing import Any

import pytest

from tests.budget.conftest import Chain, Table
from tests.routing_helpers import MEMBERS
from web_router import Budget, SharedBudget, WebRouter
from web_router.providers.max import MaxExtractProvider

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
    with SharedBudget(Budget(max_cost_usd=0.01, unpriced=0.004)) as shared:
        WebRouter().extract(URLS, provider=racing)
    assert set(chain.called) == set(MEMBERS[:2])
    assert shared.status().spent_usd == pytest.approx(0.004)
