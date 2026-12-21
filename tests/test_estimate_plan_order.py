"""``estimate()`` prices a plan in the order ``run()`` runs it: ``auto``'s own when it names none, even under a cost
cap.

Offline: the fake Exa and Tavily of :mod:`tests.attempts_helpers` answer.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.attempts_helpers import TAVILY, fake_backends
from web_router import Budget, Plan, SearchRequest, WebRouter
from web_router.routing import AttemptResult, PriceSnapshot, attempt_hooks, price_snapshot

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
