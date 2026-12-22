"""``unpriced="deny"`` and research effort: deny alone is not a cap, so no effort is chosen for the call."""

from __future__ import annotations

from web_router import Budget
from web_router.routing.attempts import Attempt
from web_router.routing.ledger import Ledger
from web_router.routing.params import shared_effort
from web_router.routing.pricing import attempt_cost
from web_router.types import ResearchRequest


def test_deny_alone_maps_no_effort_so_an_unpriced_default_is_refused_beside_a_priced_effort() -> None:
    request = ResearchRequest(query="q")
    assert shared_effort(["nimble"], Budget(unpriced="deny"), request) is None
    default = Attempt(tool="research", provider="nimble", request=request)
    assert attempt_cost(default) is None
    low = request.model_copy(update={"effort": "low"})
    assert attempt_cost(Attempt(tool="research", provider="nimble", request=low))
    assert not Ledger(Budget(unpriced="deny")).admit(default)
