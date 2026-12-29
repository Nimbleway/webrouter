"""``unpriced="deny"`` and research effort: deny alone is not a cap, so no effort is chosen for the call."""

from __future__ import annotations

from typing import Any

import pytest

from web_router import Budget, prices
from web_router.routing.attempts import Attempt
from web_router.routing.ledger import Ledger
from web_router.routing.params import shared_effort
from web_router.routing.pricing import attempt_cost
from web_router.types import ResearchRequest

REQUEST = ResearchRequest(query="q")
DENY = Budget(unpriced="deny")
DEFAULT = Attempt(tool="research", provider="nimble", request=REQUEST)


def test_deny_alone_maps_no_effort_so_an_unpriced_default_is_refused_beside_a_priced_effort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    listed = prices.price

    def without_the_default(provider: str, method: str, mode: str | None = None) -> Any:
        return None if mode is None else listed(provider, method, mode)

    monkeypatch.setattr(prices, "price", without_the_default)
    assert shared_effort(["nimble"], DENY, REQUEST) is None
    assert attempt_cost(DEFAULT) is None
    low = REQUEST.model_copy(update={"effort": "low"})
    assert attempt_cost(Attempt(tool="research", provider="nimble", request=low))
    assert not Ledger(DENY).admit(DEFAULT)


def test_deny_alone_admits_a_nimble_run_at_its_default_which_has_a_price() -> None:
    assert shared_effort(["nimble"], DENY, REQUEST) is None
    ledger = Ledger(DENY)
    assert ledger.admit(DEFAULT)
    assert ledger.spent == pytest.approx(0.1)
