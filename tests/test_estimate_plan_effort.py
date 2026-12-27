"""``estimate()`` prices a plan's research request as ``run()`` sends it: at the effort the plan names, or the
backend's default, never one picked from the budget.

Offline: the call is refused before anything is sent.
"""

from __future__ import annotations

import pytest

from web_router import Budget, BudgetExceededError, Plan, WebRouter, prices


@pytest.mark.parametrize("order", [["parallel"], None], ids=["ordered", "auto"])
def test_a_research_plan_is_priced_at_the_effort_it_runs_at(
    monkeypatch: pytest.MonkeyPatch, order: list[str] | None
) -> None:
    monkeypatch.setenv("PARALLEL_API_KEY", "test-key")
    monkeypatch.delenv("DIFFBOT_API_TOKEN", raising=False)  # free, so a key in .env would fit under the cap
    cap = Budget(max_cost_usd=0.01)
    assert prices.estimate("parallel", "research", "low") < 0.01 < prices.estimate("parallel", "research")
    plan = Plan(prompt="q", tool="research", params={"query": "q"}, providers={"research": order} if order else {})
    wr = WebRouter()
    assert wr.estimate(plan, budget=cap).candidates == (), "the default effort is over the cap"
    with pytest.raises(BudgetExceededError):
        wr.run(plan, budget=cap)
