"""A router plugin in this process sees and ranks every candidate, past the wire's 64; a remote router stays capped."""

from __future__ import annotations

from typing import Any

import pytest

from web_router.constants_remote import WIRE_MAX_NAMES
from web_router.routing.contract import Candidate, RouteRequest
from web_router.routing.entry_names import candidate_id
from web_router.routing.plugin_router import PluginRouter, RouterPluginInvalid
from web_router.routing.wire import WireError, decision_from_wire, request_to_wire

MANY = WIRE_MAX_NAMES + 16
REQUEST = RouteRequest(
    prompt="who won the 2022 world cup",
    deadline_s=1.0,
    candidates=tuple(Candidate(tool="search", provider=f"p{i}", est_cost_usd=0.001 * i) for i in range(MANY)),
)
EVERY_ID = [candidate_id("search", f"p{i}") for i in range(MANY)]


class RankAll:
    """Ranks every candidate it is shown, cheapest last, so a cut on either side shows."""

    def __init__(self) -> None:
        self.seen = 0

    def describe(self) -> dict[str, Any]:
        return {"schema": 1, "version": "1.0.0"}

    def route(self, request: dict[str, Any]) -> dict[str, Any]:
        self.seen = len(request["candidates"])
        ranked = [candidate_id(c["tool"], c["provider"], c.get("mode")) for c in reversed(request["candidates"])]
        return {"schema": 1, "tools": ["search"], "attempts": ranked}


def test_a_plugin_in_this_process_ranks_every_candidate_past_the_wire_limit() -> None:
    plugin = RankAll()
    decision = PluginRouter("rank-all", plugin).route(REQUEST)
    assert plugin.seen == MANY
    assert decision.attempts == EVERY_ID[::-1]


@pytest.mark.parametrize(
    "extra",
    [{"confidence": 2}, {"params": {"extract": {"urls": [f"https://example.com/{i}" for i in range(MANY)]}}}],
    ids=["confidence", "urls"],
)
def test_a_plugin_decision_still_meets_the_rest_of_the_contract(extra: dict[str, Any]) -> None:
    """Only the lists naming candidates go uncounted: extract's URLs stay capped, since each can be a paid call."""

    class Overreach(RankAll):
        def route(self, request: dict[str, Any]) -> dict[str, Any]:
            return {**super().route(request), **extra}

    with pytest.raises(RouterPluginInvalid):
        PluginRouter("overreach", Overreach()).route(REQUEST)


def test_the_remote_wire_keeps_its_limit_both_ways() -> None:
    assert len(request_to_wire(REQUEST)["candidates"]) == WIRE_MAX_NAMES
    with pytest.raises(WireError, match=f"more than {WIRE_MAX_NAMES} entries"):
        decision_from_wire({"schema": 1, "attempts": EVERY_ID})
