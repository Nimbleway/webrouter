"""How a price snapshot keys its overrides and names itself.

A mode is matched as the price list keys it, so an override applies however a call spells the same price; a
snapshot with overrides and no version of its own is named apart from the plain list. Offline.
"""

from __future__ import annotations

import pytest

from web_router import SearchRequest, prices
from web_router.routing import Attempt, PriceSnapshot, price_snapshot
from web_router.routing.price_snapshot import list_version
from web_router.routing.pricing import attempt_cost

DEFAULT = prices.price("tavily", "search")


def test_tavily_has_a_default_level_to_spell_two_ways() -> None:
    assert DEFAULT is not None and DEFAULT.mode == "lite"


@pytest.mark.parametrize("keyed", [None, "lite"])
@pytest.mark.parametrize("depth", [None, "lite"])
def test_an_override_prices_the_default_level_however_it_is_spelled(keyed: str | None, depth: str | None) -> None:
    attempt = Attempt(tool="search", provider="tavily", request=SearchRequest(query="q", search_depth=depth))
    with price_snapshot(PriceSnapshot(version="v", overrides={("search", "tavily", keyed): 0.0042})):
        assert attempt_cost(attempt) == 0.0042


def test_an_override_of_the_default_level_leaves_another_depth_at_the_list() -> None:
    snapshot = PriceSnapshot(version="v", overrides={("search", "tavily", None): 0.0042})
    assert snapshot.listed("search", "tavily", "fast") == prices.estimate("tavily", "search", "fast") != 0.0042


def test_overrides_with_no_version_are_named_apart_from_the_list() -> None:
    one, same, other = ({("search", "exa", None): price} for price in (0.01, 0.01, 0.02))
    named = PriceSnapshot(overrides=one).version
    assert named.startswith(list_version() + "+") and named == PriceSnapshot(overrides=same).version
    assert named != PriceSnapshot(overrides=other).version
    assert PriceSnapshot().version == list_version()
    assert PriceSnapshot(version="mine", overrides=one).version == "mine"
