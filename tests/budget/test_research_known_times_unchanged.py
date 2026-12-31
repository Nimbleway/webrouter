"""What the known-times rule leaves as it was: no time limit, a strict budget, no known time, the other methods.

The rule itself, and the shipped times these cases read, are in ``test_research_known_times.py``. Offline: every
research backend's start is replaced, and the other methods are only planned.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from tests.budget.conftest import Table
from tests.budget.test_research_known_times import (
    EVERY_TYPED_WAY,
    FIVE,
    THREE,
    Run,
    Starts,
    numbers,
    research,
    starts_fixture,  # noqa: F401  (fixture)
)
from tests.candidates_helpers import clear_keys, set_keys
from web_router import Budget, BudgetExceededError, WebRouter
from web_router.exceptions import ProviderError


@pytest.mark.parametrize(("limit", "effort"), [(60, "low"), (120, "low"), (180, "low"), (300, "high"), (600, "high")])
@pytest.mark.parametrize("keys", [THREE, ("nimble",)], ids=["three", "nimble_alone"])
def test_nimble_first_keeps_its_effort_at_each_limit(
    starts: Starts, keys: tuple[str, ...], limit: float, effort: str
) -> None:
    starts.keyed(*keys)
    research(Budget(time_limit_s=limit))
    assert starts.log == [("nimble", effort)]


@EVERY_TYPED_WAY
@pytest.mark.parametrize(
    ("keys", "budget", "started"),
    [
        (("parallel",), Budget(time_limit_s=60), ("parallel", "high")),
        (("parallel",), Budget(max_cost_usd=0.03), ("parallel", "medium")),
        # Of Parallel's efforts, medium takes 73.9 s and high costs $0.10: low alone fits both caps.
        (("parallel",), Budget(max_cost_usd=0.03, time_limit_s=60), ("parallel", "low")),
        (THREE, Budget(max_cost_usd=0.03, time_limit_s=60), ("nimble", "low")),
        (THREE, Budget(max_cost_usd=0.01, time_limit_s=60), ("parallel", "low")),
    ],
    ids=["time_alone", "cost_alone", "both", "both_with_three", "both_too_dear_for_nimble"],
)
def test_under_a_cost_cap_and_a_time_limit_the_cheapest_effort_that_fits_both_runs(
    starts: Starts, way: Callable[..., None], keys: tuple[str, ...], budget: Budget, started: Run
) -> None:
    starts.keyed(*keys)
    way(budget)
    assert starts.log == [started]


@pytest.mark.parametrize(
    ("budget", "options", "started"),
    [
        pytest.param(None, {}, [(name, None) for name in FIVE], id="no_budget"),
        pytest.param(None, {"effort": "low"}, [(name, "low") for name in FIVE], id="no_budget_at_low"),
        pytest.param(Budget(), {}, [(name, None) for name in FIVE], id="empty_budget"),
        pytest.param(
            Budget(strict=True), {"effort": "low"}, [(name, "low") for name in FIVE], id="strict_without_a_limit"
        ),
        pytest.param(Budget(max_cost_usd=0.01), {}, [("parallel", "low")], id="cost_cap_of_a_cent"),
        pytest.param(
            Budget(max_cost_usd=0.3),
            {},
            [("nimble", "low"), ("parallel", "low"), ("linkup", "low")],
            id="cost_cap_of_30_cents",
        ),
        pytest.param(
            Budget(max_cost_usd=10.0),
            {},
            [("nimble", "high"), ("parallel", "high"), ("linkup", "high")],
            id="cost_cap_of_10_dollars",
        ),
        pytest.param(Budget(max_cost_usd=2.0), {"provider": "linkup"}, [("linkup", None)], id="cost_cap_linkup_named"),
        pytest.param(
            Budget(time_limit_s=60, strict=True), {}, [("nimble", "low"), ("parallel", "low")], id="strict_at_60"
        ),
        pytest.param(
            Budget(time_limit_s=300, strict=True),
            {},
            [("nimble", "low"), ("parallel", "low"), ("linkup", "low")],
            id="strict_at_300",
        ),
    ],
)
def test_without_a_time_limit_or_with_a_strict_one_the_order_and_effort_stay(
    starts: Starts, budget: Budget | None, options: dict[str, Any], started: list[Run]
) -> None:
    starts.keyed(*FIVE)
    starts.refusing.update(FIVE)
    with pytest.raises(ProviderError):
        WebRouter().research("q", budget=budget, **options)
    assert starts.log == started


@pytest.mark.usefixtures("clock")
def test_a_strict_budget_still_words_its_own_refusal(starts: Starts) -> None:
    starts.keyed(*THREE)
    with pytest.raises(BudgetExceededError) as raised:
        research(Budget(time_limit_s=30, strict=True))
    assert starts.log == []
    assert 73.9 in numbers(raised.value.skipped["research:parallel"]), "its default, as a strict budget names it"
    assert set(raised.value.skipped) == {f"research:{name}" for name in THREE}


@EVERY_TYPED_WAY
@pytest.mark.parametrize(
    ("keys", "budget", "options", "started"),
    [
        pytest.param(("perplexity", "you"), Budget(time_limit_s=5), {}, ("perplexity", None), id="no_known_time"),
        pytest.param(
            ("perplexity",),
            Budget(time_limit_s=5),
            {"provider": "perplexity"},
            ("perplexity", None),
            id="perplexity_named_at_5",
        ),
        pytest.param(
            ("perplexity",),
            Budget(time_limit_s=600),
            {"provider": "perplexity"},
            ("perplexity", None),
            id="perplexity_named_at_600",
        ),
        pytest.param(
            ("nimble", "perplexity"),
            Budget(time_limit_s=60),
            {"effort": "max"},
            ("nimble", "max"),
            id="an_effort_nobody_timed",
        ),
        pytest.param(
            ("linkup",),
            Budget(time_limit_s=300),
            {"provider": "linkup", "effort": "medium"},
            ("linkup", "medium"),
            id="linkup_at_an_effort_nobody_timed",
        ),
        pytest.param(
            ("nimble", "diffbot"),
            Budget(time_limit_s=300, max_cost_usd=0.01),
            {},
            ("diffbot", None),
            id="a_known_time_that_fits_at_a_price_that_does_not",
        ),
        pytest.param(
            THREE, Budget(time_limit_s=30), {"vendor_options": {"x": 1}}, ("nimble", None), id="vendor_options"
        ),
        pytest.param(
            THREE, Budget(time_limit_s=30), {"provider_options": {"x": 1}}, ("nimble", None), id="provider_options"
        ),
        pytest.param(
            FIVE,
            Budget(time_limit_s=60),
            {"provider": "linkup", "vendor_options": {"x": 1}},
            ("linkup", None),
            id="vendor_options_on_linkup",
        ),
        pytest.param(
            THREE,
            Budget(time_limit_s=30),
            {"effort": "medium", "vendor_options": {"x": 1}},
            ("nimble", "medium"),
            id="vendor_options_at_an_effort",
        ),
        pytest.param(
            FIVE,
            Budget(time_limit_s=60),
            {"provider": "linkup", "effort": "high", "vendor_options": {"x": 1}},
            ("linkup", "high"),
            id="vendor_options_on_linkup_at_an_effort",
        ),
    ],
)
def test_with_no_known_time_or_one_too_dear_the_call_runs_as_before(
    starts: Starts,
    way: Callable[..., None],
    keys: tuple[str, ...],
    budget: Budget,
    options: dict[str, Any],
    started: Run,
) -> None:
    starts.keyed(*keys)
    way(budget, **options)
    assert starts.log == [started]


@EVERY_TYPED_WAY
@pytest.mark.parametrize(
    ("keys", "effort", "started"),
    [
        (("nimble",), None, [("nimble", "low")]),
        (("nimble",), "low", [("nimble", "low")]),
        (("parallel",), None, [("parallel", "high")]),
        (("parallel",), "low", [("parallel", "low")]),
        (("perplexity",), None, [("perplexity", None)]),
        (("perplexity",), "low", [("perplexity", "low")]),
        (("perplexity",), "medium", [("perplexity", "medium")]),
        (("you",), None, [("you", None)]),
        (("you",), "low", [("you", "low")]),
        (("you",), "medium", [("you", "medium")]),
        (THREE, None, [("nimble", "low"), ("parallel", "low"), ("perplexity", "low")]),
        (THREE, "low", [("nimble", "low"), ("parallel", "low"), ("perplexity", "low")]),
        (THREE, "medium", [("perplexity", "medium")]),
        (FIVE, "low", [("nimble", "low"), ("parallel", "low"), ("perplexity", "low"), ("you", "low")]),
    ],
)
def test_at_60_seconds_the_backends_that_ran_before_still_run_in_the_same_order(
    starts: Starts, way: Callable[..., None], keys: tuple[str, ...], effort: str | None, started: list[Run]
) -> None:
    """None of these is too slow, and nothing known to fit is behind one of unknown time."""
    starts.keyed(*keys)
    starts.refusing.update(keys)
    with pytest.raises(ProviderError):
        way(Budget(time_limit_s=60), **({"effort": effort} if effort else {}))
    assert starts.log == started


@pytest.mark.parametrize(
    ("tool", "unknown", "known"),
    [
        ("search", "tavily", "exa"),
        ("extract", "tavily", "firecrawl"),
        ("answer", "perplexity", "linkup"),
        ("browse", "browser-use", "anchor"),
    ],
)
@pytest.mark.parametrize(("p90", "stays"), [(1.0, True), (9.0, False)], ids=["fits", "does_not_fit"])
def test_every_other_method_keeps_a_backend_of_unknown_time_in_its_place(
    monkeypatch: pytest.MonkeyPatch, priced: Table, tool: Any, unknown: str, known: str, p90: float, stays: bool
) -> None:
    set_keys(clear_keys(monkeypatch), unknown, known)
    priced[known] = (None, p90)
    plan = WebRouter().plan("read https://example.com/a", tool=tool, budget=Budget(time_limit_s=5))
    ids = [f"{tool}:{unknown}", f"{tool}:{known}"]
    assert [one for one in plan.decision.merged or () if one in ids] == (ids if stays else ids[:1])
