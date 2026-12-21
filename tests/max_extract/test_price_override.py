"""``max`` under a price snapshot: its members are priced, never the race itself, so a cap holds for what they bill."""

from __future__ import annotations

import pytest

from tests.max_extract.conftest import URL, _member, _Recorder
from web_router import Budget, BudgetExceededError, InvalidParameterError, WebRouter
from web_router.routing import PriceSnapshot, price_snapshot
from web_router.types import ExtractRequest

MEMBERS = {("extract", "win", None): 0.02, ("extract", "lose", None): 0.02}


@pytest.mark.parametrize("key", [("extract", "max", None), ("search", "auto", None), ("extract", "max", "fast")])
def test_a_backend_that_routes_to_others_takes_no_override(key: tuple[str, str, str | None]) -> None:
    with pytest.raises(InvalidParameterError, match="routes to other backends"):
        PriceSnapshot(version="t", overrides={**MEMBERS, key: 0.01})


def test_max_stays_unpriced_and_a_cost_cap_refuses_it(members: _Recorder) -> None:
    _member(members, "win")
    _member(members, "lose")
    with (
        WebRouter(provider_config={"max": {"chain": ["win", "lose"]}}) as wr,
        price_snapshot(PriceSnapshot(version="v1", overrides=MEMBERS)),
    ):
        estimate = wr.estimate(ExtractRequest(urls=[URL]), provider="max")
        with pytest.raises(BudgetExceededError):
            wr.extract(URL, provider="max", budget=Budget(max_cost_usd=0.015))
    assert estimate.upper_bound_usd is None and estimate.unpriced == ("extract:max",)
    assert members.started == [], "refused before any member is started"
