"""An answer withheld after the backend billed it (a weaker safe-search echo): charged the cost it stated, once.

Through the public routers, on the fake chain of :mod:`tests.budget.conftest`, with prices the test sets.
"""

from __future__ import annotations

import pytest

from tests.budget.conftest import Chain, Table, scoped
from web_router import Budget, WebRouter
from web_router.constants_cost import COST_ESTIMATED, COST_REPORTED
from web_router.exceptions import ProviderError
from web_router.providers._safe_search_served import governance_leak
from web_router.types import SearchResponse

SHARED = Budget(max_cost_usd=0.10)


def _withheld(cost: float, source: str = COST_REPORTED) -> ProviderError:
    answer = SearchResponse(query="q", provider="first", results=[], cost_usd=cost, cost_source=source)
    return governance_leak("first", "weaker", answer)


@pytest.mark.parametrize("tool", ["search"], indirect=True)
@pytest.mark.parametrize("reported", [0.004, 0.03], ids=["under-estimate", "over-estimate"])
def test_a_member_withheld_after_billing_is_charged_its_stated_cost_and_the_next_answers(
    chain: Chain, priced: Table, reported: float
) -> None:
    chain.raises["first"] = _withheld(reported)
    priced.update(first=(0.02, None), second=(0.01, None))
    with WebRouter().budget(SHARED) as shared:
        response = scoped(chain, shared)
    assert response.provider == "second"
    assert (shared.status().spent_usd, shared.status().reserved_usd) == (pytest.approx(reported + 0.01), 0.0)
    assert response.decision.attempts[0].est_cost_usd == 0.02, "the record keeps the estimate"


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_a_named_backend_withheld_after_billing_is_charged_its_stated_cost_once(chain: Chain, priced: Table) -> None:
    chain.raises["first"] = _withheld(0.009)
    priced.update(first=(0.02, None))
    with WebRouter().budget(SHARED) as shared, pytest.raises(ProviderError, match="weaker"):
        shared.search("q", provider="first")
    assert (shared.status().spent_usd, shared.status().reserved_usd) == (pytest.approx(0.009), 0.0)


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_a_withheld_answer_that_states_no_cost_stays_charged_its_estimate(chain: Chain, priced: Table) -> None:
    chain.raises["first"] = _withheld(0.5, COST_ESTIMATED)
    priced.update(first=(0.02, None))
    with WebRouter().budget(SHARED) as shared, pytest.raises(ProviderError):
        shared.search("q", provider="first")
    assert shared.status().spent_usd == 0.02


def test_the_error_keeps_the_stated_cost_and_nothing_of_the_answer() -> None:
    assert (_withheld(0.009).billed, _withheld(0.009, COST_ESTIMATED).billed) == (0.009, None)
