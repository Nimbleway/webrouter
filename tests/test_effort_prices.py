"""A search ``effort`` is priced as the vendor tier it sends, and a depth the vendor bills alike at the same price."""

from __future__ import annotations

from typing import Any

import pytest

from web_router import prices, registry
from web_router.constants_modes import VENDOR_SEP
from web_router.routing.attempts import Attempt
from web_router.routing.effort_tiers import TIER_BY_EFFORT
from web_router.routing.price_snapshot import PriceKey, PriceSnapshot, price_snapshot
from web_router.routing.pricing import attempt_cost, attempt_p90, measured_costs
from web_router.types import SearchRequest

TYPE_FIELD = {
    "exa": "type",
    "exa-mcp": "type",
    "keenable": "mode",
    "linkup": "depth",
    "parallel": "mode",
    "perplexity": "search_type",
}
"""The payload field each backend names its tier in."""


def attempt(provider: str, **options: Any) -> Attempt:
    return Attempt(tool="search", provider=provider, request=SearchRequest(query="q", **options))


def sent(provider: str, effort: str | None) -> str | None:
    backend = registry.get_provider_class(provider)(api_key="made-up")
    return backend._build_payload(SearchRequest(query="q", effort=effort)).get(TYPE_FIELD[provider])  # type: ignore[attr-defined, arg-type]


@pytest.mark.parametrize("provider", TIER_BY_EFFORT)
@pytest.mark.parametrize("effort", ["low", "high", "max"])
def test_an_effort_costs_what_the_tier_the_provider_really_sends_costs(provider: str, effort: str) -> None:
    value = sent(provider, effort)
    tier = f"{provider}{VENDOR_SEP}{value}" if value else None
    assert attempt_cost(attempt(provider, effort=effort)) == prices.estimate(provider, "search", tier)


@pytest.mark.parametrize("provider", TIER_BY_EFFORT)
def test_medium_effort_sends_the_default(provider: str) -> None:
    assert sent(provider, "medium") == sent(provider, None)


@pytest.mark.parametrize("provider", [*TIER_BY_EFFORT, "nimble", "exa:exa-instant"])
def test_medium_effort_costs_the_default(provider: str) -> None:
    assert attempt_cost(attempt(provider, effort="medium")) == attempt_cost(attempt(provider))


@pytest.mark.parametrize(
    ("provider", "options", "cost"),
    [
        ("linkup", {"effort": "low"}, 0.005),
        ("linkup", {"effort": "max"}, 0.05),
        ("perplexity", {"effort": "low", "search_depth": "lite"}, 0.001),
        ("perplexity", {"search_depth": "lite"}, 0.005),
        ("brave", {"search_depth": "lite"}, 0.005),
        ("keenable", {"search_depth": "fast"}, 0.004),
        ("exa", {"effort": "max", "search_depth": "deep"}, prices.estimate("exa", "search", "exa-deep")),
        ("parallel", {"effort": "high", "search_depth": "lite"}, 0.005),
    ],
)
def test_the_shipped_list_prices_an_effort_and_a_depth(provider: str, options: dict[str, Any], cost: float) -> None:
    assert attempt_cost(attempt(provider, **options)) == cost


@pytest.mark.parametrize(
    ("provider", "options"),
    [
        ("nimble", {"effort": "low"}),  # no map says which tier it sends
        ("exa", {"effort": "low", "mode": "exa-instant"}),
        ("exa:exa-instant", {"effort": "low"}),
        ("exa:exa-highlights", {"effort": "low"}),
        ("exa", {"effort": "low", "provider_options": {"type": "deep"}}),
        ("exa", {"effort": "low", "max_results": 11}),
        ("exa", {"search_depth": "lite", "max_results": 11}),
        ("parallel", {"effort": "high", "search_depth": "lite", "max_results": 11}),
        ("exa-mcp", {"effort": "low"}),  # sends a tier the list does not name
        ("parallel", {"search_depth": "lite"}),  # its default has no price
        ("brave", {"search_depth": "deep"}),  # a depth its row does not list
    ],
)
def test_what_the_list_cannot_tell_stays_unpriced(provider: str, options: dict[str, Any]) -> None:
    assert attempt_cost(attempt(provider, **options)) is None


def test_ten_results_stay_within_the_price_at_an_effort_and_a_depth() -> None:
    assert attempt_cost(attempt("exa", effort="low", search_depth="lite", max_results=10)) is not None


def test_an_efforts_p90_is_its_tiers_and_unknown_where_the_tier_is() -> None:
    measured = prices.estimate_latency("linkup", "search", "linkup-deep")
    assert measured is not None and attempt_p90(attempt("linkup", effort="max")) == measured[1]
    assert attempt_p90(attempt("nimble", effort="max")) is None


@pytest.mark.parametrize("row", [row for row in prices.prices() if row.same_price_depths])
def test_every_depth_priced_alike_is_one_the_backend_takes(row: prices.Price) -> None:
    backend = registry.get_provider_class(row.provider)
    for depth in row.same_price_depths:
        assert "search_depth" in backend.supported_parameters
        assert backend.refused_values(SearchRequest(query="q", search_depth=depth)) == {}
        assert prices.price(row.provider, "search", depth) is None, "a depth with its own row needs no second price"


def snapshot(**overrides: float) -> PriceSnapshot:
    """Exa's prices replaced by mode; ``default`` is the one with none set."""
    keyed: dict[PriceKey, float] = {
        ("search", "exa", None if mode == "default" else mode.replace("_", "-")): usd for mode, usd in overrides.items()
    }
    return PriceSnapshot(version="test", overrides=keyed)


def test_an_override_covers_the_depths_billed_alike_and_a_depths_own_override_wins() -> None:
    lite = attempt("exa", search_depth="lite")
    assert attempt_cost(lite, snapshot(default=0.5)) == 0.5
    assert attempt_cost(lite, snapshot(default=0.5, lite=0.25)) == 0.25
    assert attempt_cost(attempt("exa", effort="low", search_depth="lite"), snapshot(exa_lite=0.75)) == 0.75


def test_an_override_reaches_no_unlisted_depth_and_a_flags_own_override_covers_its_depths() -> None:
    flagged = "brave-extra-snippets"
    default: dict[PriceKey, float] = {("search", "brave", None): 0.5}
    brave = PriceSnapshot(version="test", overrides=default)
    assert brave.listed("search", "brave", "lite") == 0.5
    assert brave.listed("search", "brave", "deep") is None
    assert brave.listed("search", "brave", f"lite+{flagged}") == brave.listed("search", "brave", flagged) == 0.005
    both = PriceSnapshot(version="test", overrides=default | {("search", "brave", flagged): 0.75})
    assert both.listed("search", "brave", f"lite+{flagged}") == 0.75


def test_an_effort_takes_its_tiers_override_not_the_defaults() -> None:
    default: dict[PriceKey, float] = {("search", "exa", None): 0.5}
    with price_snapshot(PriceSnapshot(version="test", overrides=default)):
        assert attempt_cost(attempt("exa", effort="max")) == 0.022
    with price_snapshot(PriceSnapshot(version="test", overrides=default | {("search", "exa", "exa-deep"): 0.75})):
        assert attempt_cost(attempt("exa", effort="max")) == 0.75


def test_every_backend_that_takes_an_effort_is_in_the_map() -> None:
    """``auto`` sends nothing itself, and a litellm variant is billed by LiteLLM, not at the vendor's tier."""
    takes = {
        name
        for name in registry._BUILTIN_PROVIDERS
        if "effort" in registry.get_provider_class(name).supported_parameters
    }
    assert takes - {"auto", "exa-litellm", "parallel-litellm"} == set(TIER_BY_EFFORT)


def test_a_measured_cost_prices_the_depths_billed_alike_but_no_other() -> None:
    default = {("search", "parallel", None): 0.004}  # the list has no price for Parallel's default search
    with measured_costs(default):
        assert [attempt_cost(attempt("parallel", search_depth=depth)) for depth in (None, "lite")] == [0.004, 0.004]
        assert attempt_cost(attempt("parallel", search_depth="deep")) is None
        assert attempt_cost(attempt("parallel", search_depth="lite", max_results=11)) is None
    with measured_costs(default | {("search", "parallel", "lite"): 0.006}):
        assert attempt_cost(attempt("parallel", search_depth="lite")) == 0.006
        assert attempt_cost(attempt("parallel", search_depth="fast")) == 0.004
    with measured_costs(default | {("search", "parallel", "lite"): 0.0}):
        assert attempt_cost(attempt("parallel", search_depth="lite")) == 0.0
