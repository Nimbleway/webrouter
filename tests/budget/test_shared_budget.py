"""``SharedBudget``: one budget every router's calls inside the block spend from, per caller.

On the static order through the public routers, with prices the test sets (:mod:`tests.budget.conftest`).
"""

from __future__ import annotations

import asyncio

import pytest

from tests.budget.conftest import ARGS, Chain, Table
from web_router import AsyncWebRouter, Budget, BudgetExceededError, SharedBudget, WebRouter

LIMIT = Budget(max_cost_usd=0.10)


def _search(router: WebRouter, chain: Chain) -> object:
    return router.search(ARGS["search"], provider=chain.auto())


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_every_routers_calls_spend_from_it(chain: Chain, priced: Table) -> None:
    priced.update(first=(0.06, None))
    one, two = WebRouter(), WebRouter()
    with SharedBudget(LIMIT) as shared:
        _search(one, chain)
        with pytest.raises(BudgetExceededError):
            _search(two, chain)
    assert chain.called == ["first"] and shared.status().spent_usd == pytest.approx(0.06)


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_calls_outside_the_block_are_not_held_to_it(chain: Chain, priced: Table) -> None:
    priced.update(first=(0.06, None))
    router = WebRouter()
    with SharedBudget(Budget(max_cost_usd=0.01)), pytest.raises(BudgetExceededError):
        _search(router, chain)
    _search(router, chain)
    assert chain.called == ["first"]


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_a_routers_own_scope_inside_it_still_applies(chain: Chain, priced: Table) -> None:
    priced.update(first=(0.06, None), second=(0.06, None), third=(0.06, None))
    router = WebRouter()
    outer, own = SharedBudget(Budget(max_cost_usd=1.0)), router.budget(Budget(max_cost_usd=0.01))
    with outer, own, pytest.raises(BudgetExceededError):
        _search(router, chain)
    assert chain.called == [] and outer.status().spent_usd == 0.0


@pytest.mark.parametrize("tool", ["search"], indirect=True)
async def test_concurrent_tasks_each_spend_from_their_own(chain: Chain, priced: Table) -> None:
    priced.update(first=(0.06, None))
    router = AsyncWebRouter()

    async def caller() -> float:
        async with SharedBudget(LIMIT) as mine:
            await router.search(ARGS["search"], provider=chain.auto())
            await asyncio.sleep(0)
            return mine.status().spent_usd

    spent = await asyncio.gather(caller(), caller())
    assert spent == [pytest.approx(0.06), pytest.approx(0.06)] and chain.called == ["first", "first"]
