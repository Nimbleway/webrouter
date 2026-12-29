"""A call a policy hook refuses before it runs sent nothing, so it spends none of a shared budget."""

from __future__ import annotations

import pytest

from tests.budget.conftest import Chain, Table
from tests.hook_helpers import Refuser
from web_router import Budget, PolicyError, WebRouter


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_a_call_a_hook_refuses_spends_nothing(chain: Chain, priced: Table) -> None:
    priced.update(first=(0.04, None))
    with WebRouter(hooks=[Refuser()]).budget(Budget(max_cost_usd=0.10)) as shared:
        with pytest.raises(PolicyError):
            shared.search("a secret", provider="first")
        status = shared.status()
    assert (status.spent_usd, status.reserved_usd) == (0.0, 0.0) and chain.called == []
