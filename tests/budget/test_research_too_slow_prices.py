"""Research under a time limit and a cost cap: a backend too slow gives its time, one too dear its price.

Nimble costs $0.025 at low, Linkup $0.25 at low and Diffbot nothing; Perplexity and You.com have no known price, so
neither fits a cap. The times are those of ``test_research_known_times.py``, and nothing is sent here either.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping

import pytest

from tests.budget.test_research_known_times import (
    EVERY_TYPED_WAY,
    EVERY_WAY,
    FIVE,
    THREE,
    Starts,
    numbers,
    starts_fixture,  # noqa: F401  (fixture)
)
from web_router import AsyncWebRouter, Budget, BudgetExceededError, WebRouter

REFUSED = pytest.mark.parametrize(
    ("keys", "budget", "slow", "dear"),
    [
        (
            FIVE,
            Budget(time_limit_s=30, max_cost_usd=2.0),
            {"nimble": 58.4, "parallel": 43.1, "linkup": 283.2},
            {"perplexity", "you"},
        ),
        (THREE, Budget(time_limit_s=30, max_cost_usd=0.001), {"nimble": 58.4, "parallel": 43.1}, {"perplexity"}),
        # Nimble low is in time, and its price alone is over the cap.
        (("nimble", "linkup"), Budget(time_limit_s=60, max_cost_usd=0.02), {"linkup": 283.2}, {"nimble"}),
    ],
    ids=["five", "three", "nimble_in_time"],
)


def _assert_reasons(reasons: Mapping[str, str], slow: dict[str, float], dear: set[str]) -> None:
    """``reasons`` names the backends of ``slow``, each with its time, and those of ``dear``, each with its price."""
    assert set(reasons) == {f"research:{name}" for name in (*slow, *dear)}
    for name, seconds in slow.items():
        reason = reasons[f"research:{name}"]
        assert seconds in {round(number, 1) for number in numbers(reason)}, reason
    for name in dear:
        reason = reasons[f"research:{name}"]
        assert ("price" in reason or "$" in reason) and "p90" not in reason, reason


@EVERY_WAY
@REFUSED
def test_a_backend_refused_for_its_price_alone_keeps_the_price_as_its_reason(
    starts: Starts,
    way: Callable[..., None],
    keys: tuple[str, ...],
    budget: Budget,
    slow: dict[str, float],
    dear: set[str],
) -> None:
    starts.keyed(*keys)
    with pytest.raises(BudgetExceededError) as raised:
        way(budget)
    assert starts.log == []
    _assert_reasons(raised.value.skipped, slow, dear)


@EVERY_TYPED_WAY
def test_at_an_effort_the_caller_names_the_price_stays_the_reason_too(starts: Starts, way: Callable[..., None]) -> None:
    starts.keyed(*FIVE)
    with pytest.raises(BudgetExceededError) as raised:
        way(Budget(time_limit_s=30, max_cost_usd=2.0), effort="high")  # Linkup high costs $1.50, and nobody timed it
    assert starts.log == []
    slow = {"nimble": 180.7, "parallel": 43.1, "linkup": 283.2}
    _assert_reasons(raised.value.skipped, slow, {"perplexity", "you"})


@REFUSED
def test_a_plan_with_nothing_to_run_gives_the_same_reasons(
    starts: Starts, keys: tuple[str, ...], budget: Budget, slow: dict[str, float], dear: set[str]
) -> None:
    starts.keyed(*keys)
    for plan in (
        WebRouter().plan("q", tool="research", budget=budget),
        asyncio.run(AsyncWebRouter().plan("q", tool="research", budget=budget)),
    ):
        assert plan.decision.merged == []
        _assert_reasons(plan.decision.dropped or {}, slow, dear)


@EVERY_WAY
@pytest.mark.parametrize("keys", [("nimble", "diffbot"), (*FIVE, "diffbot")], ids=["nimble", "five"])
@pytest.mark.parametrize("cap", [0.01, 2.0])
def test_the_free_backend_of_unknown_time_runs_where_the_others_are_too_slow_or_too_dear(
    starts: Starts, way: Callable[..., None], keys: tuple[str, ...], cap: float
) -> None:
    starts.keyed(*keys)
    way(Budget(time_limit_s=30, max_cost_usd=cap))
    assert starts.log == [("diffbot", None)]
