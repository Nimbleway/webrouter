"""The merge rule's rule 5 on fallbacks: a router's options are checked on the backends it ranked, and a fallback it
did not rank stays in the order only where it takes them and they fit the budget.

Prices come from the shipped price list: research on nimble is $0.5 at high, parallel's is $0.1.
"""

from __future__ import annotations

import pytest

from tests.merge_helpers import merge_with
from web_router import Budget, RouteDecision
from web_router.registry import get_research_provider_class
from web_router.routing.merge_params import fallback_refusal
from web_router.types import ExtractRequest

HIGH = {"research": {"effort": "high"}}


def test_a_fallback_that_does_not_take_the_option_is_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    parallel = get_research_provider_class("parallel")
    monkeypatch.setattr(parallel, "supported_parameters", parallel.supported_parameters - {"effort"})
    merged = merge_with(RouteDecision(providers={"research": ["nimble"]}, params=HIGH), pinned="research")
    assert merged.params == {"effort": "high"}
    assert merged.providers == ("nimble",)
    assert "does not take effort" in merged.notes.ignored["research:parallel"]


def test_a_fallback_the_option_would_push_over_the_budget_is_left_out() -> None:
    decision = RouteDecision(providers={"research": ["parallel"]}, params=HIGH)
    merged = merge_with(decision, pinned="research", budget=Budget(max_cost_usd=0.2))
    assert merged.params == {"effort": "high"}, "it fits on parallel, the backend the router ranked"
    assert merged.providers == ("parallel",)
    assert "left out as a fallback" in merged.notes.ignored["research:nimble"]


def test_a_fallback_that_takes_the_option_and_fits_stays() -> None:
    merged = merge_with(RouteDecision(providers={"research": ["parallel"]}, params=HIGH), pinned="research")
    assert merged.params == {"effort": "high"}
    assert merged.providers == ("parallel", "nimble")
    assert "research:nimble" not in merged.notes.ignored


def test_with_nothing_ranked_every_backend_in_the_order_is_held_to_the_option() -> None:
    merged = merge_with(RouteDecision(params=HIGH), pinned="research", budget=Budget(max_cost_usd=0.2))
    assert merged.params == {}, "nimble's high is over the budget, and the router ranked no backend"
    assert set(merged.providers) == {"parallel", "nimble"}


def test_a_ranked_backend_the_router_also_excluded_does_not_empty_the_order() -> None:
    """The options are checked on the ranked backends still in the order: here none, so on every one left."""
    decision = RouteDecision(providers={"research": ["parallel"]}, exclude={"research:parallel": "down"}, params=HIGH)
    merged = merge_with(decision, pinned="research", budget=Budget(max_cost_usd=0.2))
    assert merged.providers == ("nimble",)
    assert merged.params == {}, "nimble's high is over the budget, so the option is dropped, not the backend"
    assert "over the $0.2 cost cap" in merged.notes.ignored["params.research.effort"]


def test_a_fallback_left_out_names_each_option_it_was_priced_with() -> None:
    decision = RouteDecision(providers={"research": ["parallel"]}, params=HIGH)
    merged = merge_with(decision, pinned="research", budget=Budget(max_cost_usd=0.2))
    assert "research:nimble with effort=high" in merged.notes.ignored["research:nimble"]
    assert "as set" not in merged.notes.ignored["research:nimble"]


def test_a_fallback_note_shows_urls_by_count_not_their_text() -> None:
    url = "https://example.com/private path?token=abc"
    request = ExtractRequest(urls=["https://example.com/"])
    why = fallback_refusal("extract", {"urls": [url]}, request, "tavily", Budget(max_cost_usd=0.000001), False)
    assert why is not None and "1 URLs" in why
    assert "private" not in why and "token" not in why
