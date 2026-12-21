"""A ``Deny`` under a ``SharedBudget``: the call stops with the violation, not a budget refusal, and holds nothing.

On the static order through the public routers, with prices the test sets (:mod:`tests.budget.conftest`).
"""

from __future__ import annotations

import pytest

from tests.budget.conftest import ARGS, Chain, Table
from web_router import Budget, GovernanceViolation, ProviderError, SharedBudget, WebRouter
from web_router.routing import Attempt, Deny, attempt_hooks


def _deny_second(attempt: Attempt) -> bool | Deny:
    return Deny("not for this key") if attempt.provider == "second" else True


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_a_denial_after_a_failure_settles_and_releases_every_hold(chain: Chain, priced: Table) -> None:
    priced.update(first=(0.06, None), second=(0.06, None), third=(0.06, None))
    chain.raises["first"] = ProviderError("first", "refused")
    with SharedBudget(Budget(max_cost_usd=1.0)) as shared, attempt_hooks(admit=_deny_second):
        with pytest.raises(GovernanceViolation):
            WebRouter().search(ARGS["search"], provider=chain.auto())
        status = shared.status()
    assert chain.called == ["first"]
    assert status.reserved_usd == 0.0 and status.spent_usd <= 0.06


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_a_denial_beside_a_budget_skip_is_still_the_violation(chain: Chain, priced: Table) -> None:
    priced.update(first=(0.50, None), second=(0.06, None), third=(0.06, None))
    with SharedBudget(Budget(max_cost_usd=0.10)) as shared, attempt_hooks(admit=_deny_second):
        with pytest.raises(GovernanceViolation):
            WebRouter().search(ARGS["search"], provider=chain.auto())
        status = shared.status()
    assert chain.called == [] and status.spent_usd == 0.0 and status.reserved_usd == 0.0
