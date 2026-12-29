"""Research under a time limit: when the call is refused, and what the refusal says.

It is refused only when every backend it could try is: a backend of unknown time still runs, and one an ``admit``
hook refuses counts for nothing. A backend too slow gives its time, also where its price does not fit either. The
shipped times and prices are those of ``test_research_known_times.py``; nothing is sent here either.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from typing import Any

import pytest

from tests.budget.test_research_known_times import (
    EVERY_TYPED_WAY,
    EVERY_WAY,
    FIVE,
    RECORDS,
    THREE,
    Starts,
    numbers,
    starts_fixture,  # noqa: F401  (fixture)
)
from web_router import AsyncWebRouter, Budget, BudgetExceededError, GovernanceViolation, Plan, WebRouter
from web_router.constants_budget import SKIP_NO_TIME
from web_router.exceptions import DeadlineExceededError, UnsupportedParameterError
from web_router.providers._deadline import call_deadline
from web_router.routing import pool
from web_router.routing.attempt_hooks import attempt_hooks
from web_router.types import ResearchRequest

Times = dict[str, float]
"""The backends a refusal names, each with the seconds its reason gives."""


def _admitting(*names: str) -> Any:
    """Every attempt on another backend than ``names`` refused, as a server refuses one its caller may not use."""
    return attempt_hooks(admit=lambda attempt: attempt.provider in names)


def _plans(budget: Budget) -> list[Plan]:
    """The plan each router makes for a research prompt."""
    aplan = AsyncWebRouter().plan("q", tool="research", budget=budget)
    return [WebRouter().plan("q", tool="research", budget=budget), asyncio.run(aplan)]


def _assert_reasons(reasons: Mapping[str, str], times: Times) -> None:
    """``reasons`` names the backends of ``times`` and no other, each with its time."""
    assert set(reasons) == {f"research:{name}" for name in times}
    for name, seconds in times.items():
        reason = reasons[f"research:{name}"]
        assert seconds in _tenths(reason), reason


def _tenths(text: str) -> set[float]:
    """Every number in ``text`` to one decimal: a time may be given with more."""
    return {round(number, 1) for number in numbers(text)}


# -- A known time in time, at too high a price ---------------------------------

TOO_DEAR = pytest.mark.parametrize(
    ("keys", "budget"),
    [
        # Nimble low takes 58.4 s at $0.025.
        (("nimble", "diffbot"), Budget(time_limit_s=60, max_cost_usd=0.02)),
        # Parallel low takes 43.2 s at $0.005; its default, medium, takes 73.9 s.
        (("parallel", "diffbot"), Budget(time_limit_s=60, max_cost_usd=0.004)),
    ],
    ids=["nimble", "parallel"],
)


@EVERY_WAY
@TOO_DEAR
def test_an_effort_in_time_but_too_dear_leaves_the_free_backend_to_run(
    starts: Starts, way: Callable[..., None], keys: tuple[str, ...], budget: Budget
) -> None:
    starts.keyed(*keys)
    way(budget)
    assert starts.log == [("diffbot", None)]


@TOO_DEAR
def test_a_plan_and_an_estimate_offer_the_free_backend_alone(
    starts: Starts, keys: tuple[str, ...], budget: Budget
) -> None:
    starts.keyed(*keys)
    for plan in _plans(budget):
        assert plan.decision.merged == ["research:diffbot"]
    estimate = WebRouter().estimate(ResearchRequest(query="q"), budget=budget)
    assert [candidate.id for candidate in estimate.candidates] == ["research:diffbot"]


# -- A backend an admit hook refuses -------------------------------------------


@EVERY_WAY
def test_the_known_times_of_refused_backends_do_not_stop_the_one_admitted(
    starts: Starts, way: Callable[..., None]
) -> None:
    starts.keyed(*THREE)
    with _admitting("perplexity"):
        way(Budget(time_limit_s=30))
    assert starts.log == [("perplexity", None)]


@EVERY_WAY
def test_an_admitted_backend_too_slow_leaves_the_other_admitted_one_to_run(
    starts: Starts, way: Callable[..., None]
) -> None:
    starts.keyed(*THREE)
    with _admitting("nimble", "perplexity"):
        way(Budget(time_limit_s=30))
    assert starts.log == [("perplexity", None)]


@EVERY_WAY
def test_a_refusal_for_time_never_names_a_backend_the_hook_refused(starts: Starts, way: Callable[..., None]) -> None:
    starts.keyed(*THREE, "linkup")
    with _admitting("nimble", "parallel"), pytest.raises(BudgetExceededError) as raised:
        way(Budget(time_limit_s=30))
    assert starts.log == []
    _assert_reasons(raised.value.skipped, {"nimble": 58.4, "parallel": 43.1})
    assert "perplexity" not in str(raised.value) and "linkup" not in str(raised.value)
    assert 283.2 not in _tenths(str(raised.value))


def test_a_plan_refused_for_time_never_names_a_backend_the_hook_refused(starts: Starts) -> None:
    starts.keyed(*THREE, "linkup")
    with _admitting("nimble", "parallel"):
        plans = _plans(Budget(time_limit_s=30))
    for plan in plans:
        assert plan.decision.merged == []
        _assert_reasons(plan.decision.dropped or {}, {"nimble": 58.4, "parallel": 43.1})


@EVERY_TYPED_WAY
def test_a_named_backend_the_hook_refuses_is_a_violation_whatever_its_time(
    starts: Starts, way: Callable[..., None]
) -> None:
    starts.keyed("nimble")
    with _admitting("perplexity"), pytest.raises(GovernanceViolation):
        way(Budget(time_limit_s=30), provider="nimble")
    assert starts.log == []


# -- What the refusal says -----------------------------------------------------


@EVERY_TYPED_WAY
@pytest.mark.parametrize(
    ("keys", "budget", "options", "times"),
    [
        (("nimble", "linkup"), Budget(time_limit_s=30, max_cost_usd=0.01), {}, {"nimble": 58.4, "linkup": 283.2}),
        (("linkup",), Budget(time_limit_s=60, max_cost_usd=0.10), {"provider": "linkup"}, {"linkup": 283.2}),
    ],
    ids=["nimble_and_linkup", "linkup_named"],
)
def test_a_refusal_for_time_gives_the_time_where_the_price_does_not_fit_either(
    starts: Starts,
    way: Callable[..., None],
    keys: tuple[str, ...],
    budget: Budget,
    options: dict[str, Any],
    times: Times,
) -> None:
    starts.keyed(*keys)
    with pytest.raises(BudgetExceededError) as raised:
        way(budget, **options)
    assert starts.log == []
    _assert_reasons(raised.value.skipped, times)


REFUSED = pytest.mark.parametrize(
    ("keys", "budget", "times"),
    [
        (("nimble",), Budget(time_limit_s=30), {"nimble": 58.4}),
        (("linkup",), Budget(time_limit_s=60), {"linkup": 283.2}),
        (("nimble", "parallel"), Budget(time_limit_s=30), {"nimble": 58.4, "parallel": 43.1}),
        (("parallel", "linkup"), Budget(time_limit_s=30), {"parallel": 43.1, "linkup": 283.2}),
        (("nimble", "linkup"), Budget(time_limit_s=30), {"nimble": 58.4, "linkup": 283.2}),
    ],
    ids=["nimble", "linkup", "nimble_parallel", "parallel_linkup", "nimble_linkup"],
)


@EVERY_WAY
@REFUSED
def test_a_refusal_gives_every_backend_its_quickest_known_time(
    starts: Starts, way: Callable[..., None], keys: tuple[str, ...], budget: Budget, times: Times
) -> None:
    starts.keyed(*keys)
    with pytest.raises(BudgetExceededError) as raised:
        way(budget)
    assert starts.log == []
    _assert_reasons(raised.value.skipped, times)


@REFUSED
def test_a_plan_with_nothing_to_run_gives_the_same_reasons(
    starts: Starts, keys: tuple[str, ...], budget: Budget, times: Times
) -> None:
    starts.keyed(*keys)
    for plan in _plans(budget):
        assert plan.decision.merged == []
        _assert_reasons(plan.decision.dropped or {}, times)


@EVERY_TYPED_WAY
@pytest.mark.parametrize(
    ("keys", "limit", "effort", "times"),
    [
        (("parallel", "linkup"), 30, "low", {"parallel": 43.2, "linkup": 283.2}),  # Parallel is quicker at high
        (("parallel", "linkup"), 60, "medium", {"parallel": 73.9, "linkup": 283.2}),
        (("nimble", "parallel"), 60, "medium", {"nimble": 135.7, "parallel": 73.9}),
        (("nimble", "parallel"), 40, "max", {"nimble": 58.4, "parallel": 43.3}),
        (("nimble", "parallel", "linkup"), 30, "high", {"nimble": 180.7, "parallel": 43.1, "linkup": 283.2}),
    ],
)
def test_a_refusal_at_the_effort_the_caller_named_gives_the_time_at_it_or_the_quickest_known(
    starts: Starts, way: Callable[..., None], keys: tuple[str, ...], limit: float, effort: str, times: Times
) -> None:
    starts.keyed(*keys)
    with pytest.raises(BudgetExceededError) as raised:
        way(Budget(time_limit_s=limit), effort=effort)
    assert starts.log == []
    _assert_reasons(raised.value.skipped, times)


@EVERY_TYPED_WAY
@pytest.mark.parametrize(
    ("provider", "limit", "options", "seconds"),
    [
        ("linkup", 60, {}, 283.2),
        ("linkup", 60, {"effort": "high"}, 283.2),
        ("nimble", 30, {"effort": "max"}, 58.4),
        ("nimble", 60, {"effort": "max", **RECORDS}, 135.7),  # an enrichment is refused at low: medium is its quickest
        ("parallel", 60, {"effort": "medium"}, 73.9),  # quicker at high, which is not what the call asks for
    ],
    ids=["linkup", "linkup_high", "nimble_max", "nimble_max_enrichment", "parallel_medium"],
)
def test_a_named_backend_too_slow_is_refused_with_its_time(
    starts: Starts, way: Callable[..., None], provider: str, limit: float, options: dict[str, Any], seconds: float
) -> None:
    starts.keyed(*FIVE)
    with pytest.raises(BudgetExceededError) as raised:
        way(Budget(time_limit_s=limit), provider=provider, **options)
    assert starts.log == []
    _assert_reasons(raised.value.skipped, {provider: seconds})


# -- An option the vendor cannot map -------------------------------------------


@EVERY_TYPED_WAY
@pytest.mark.parametrize(
    ("keys", "limit", "options", "vendor"),
    [(THREE, 30, {}, "auto"), (("linkup",), 60, {"provider": "linkup"}, "linkup")],
    ids=["auto", "linkup_named"],
)
def test_an_option_the_vendor_cannot_map_is_the_error_whatever_the_time_limit(
    starts: Starts, way: Callable[..., None], keys: tuple[str, ...], limit: float, options: dict[str, Any], vendor: str
) -> None:
    starts.keyed(*keys)
    with pytest.raises(UnsupportedParameterError) as raised:
        way(Budget(time_limit_s=limit), **RECORDS, **options)
    assert starts.log == []
    assert "records" in str(raised.value) and vendor in str(raised.value)


@EVERY_TYPED_WAY
def test_an_option_the_vendor_maps_leaves_the_refusal_for_time(starts: Starts, way: Callable[..., None]) -> None:
    starts.keyed("nimble")
    with pytest.raises(BudgetExceededError) as raised:
        way(Budget(time_limit_s=30), provider="nimble", **RECORDS)
    assert starts.log == []
    _assert_reasons(raised.value.skipped, {"nimble": 135.7})  # an enrichment is refused at low


# -- No time left, or part of it gone ------------------------------------------


@pytest.fixture
def one_clock(monkeypatch: pytest.MonkeyPatch, clock: Any) -> Any:
    """The fake clock for a shared budget too, so a test spends its time without waiting."""
    monkeypatch.setattr(pool, "time", clock)
    return clock


def _late(asynchronous: bool, method: str, clock: Any, gone: float, **options: Any) -> None:
    """``method`` called in a shared budget of 60 s, ``gone`` seconds after it was opened."""
    budget = Budget(time_limit_s=60)

    async def main() -> None:
        router = AsyncWebRouter()
        async with router.budget(budget):
            clock.now += gone
            await getattr(router, method)("q", **options)

    if asynchronous:
        asyncio.run(main())
        return
    router = WebRouter()
    with router.budget(budget):
        clock.now += gone
        getattr(router, method)("q", **options)


MODES = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
NAMED_OR_AUTO = pytest.mark.parametrize(
    ("options", "vendor"), [({"provider": "nimble"}, "nimble"), ({}, "auto")], ids=["nimble_named", "auto"]
)


@pytest.mark.usefixtures("one_clock")
@EVERY_TYPED_WAY
@NAMED_OR_AUTO
def test_a_time_limit_of_zero_is_refused_as_no_time_left(
    starts: Starts, way: Callable[..., None], options: dict[str, Any], vendor: str
) -> None:
    starts.keyed(*THREE)
    with pytest.raises(BudgetExceededError) as raised:
        way(Budget(time_limit_s=0), **options)
    assert starts.log == []
    assert raised.value.skipped == {f"research:{vendor}": SKIP_NO_TIME}


@MODES
@pytest.mark.parametrize("method", ["research", "submit_research"])
@NAMED_OR_AUTO
def test_a_shared_budget_whose_time_is_used_up_is_refused_as_no_time_left(
    starts: Starts, one_clock: Any, asynchronous: bool, method: str, options: dict[str, Any], vendor: str
) -> None:
    starts.keyed(*THREE)
    with pytest.raises(BudgetExceededError) as raised:
        _late(asynchronous, method, one_clock, 61, **options)
    assert starts.log == []
    assert raised.value.skipped == {f"research:{vendor}": SKIP_NO_TIME}


@EVERY_TYPED_WAY
@NAMED_OR_AUTO
@pytest.mark.parametrize("limit", [0, 30])
def test_an_enclosing_deadline_that_has_passed_is_the_error(
    starts: Starts, one_clock: Any, way: Callable[..., None], options: dict[str, Any], vendor: str, limit: float
) -> None:
    starts.keyed(*THREE)
    with call_deadline(5):
        one_clock.now += 6
        with pytest.raises(DeadlineExceededError, match=vendor):
            way(Budget(time_limit_s=limit), **options)
    assert starts.log == []


EVERY_METHOD = pytest.mark.parametrize(
    ("method", "options"), [("research", {}), ("submit_research", {}), ("run", {"tool": "research"})]
)


@MODES
@EVERY_METHOD
def test_a_shared_budget_with_half_its_time_gone_starts_none_too_slow_for_the_rest(
    starts: Starts, one_clock: Any, asynchronous: bool, method: str, options: dict[str, Any]
) -> None:
    starts.keyed(*THREE)
    _late(asynchronous, method, one_clock, 30, **options)  # 60 s would do for Nimble low, 30 s does not
    assert starts.log == [("perplexity", None)]


@MODES
@pytest.mark.parametrize("method", ["research", "submit_research"])
def test_an_effort_nobody_timed_is_refused_once_the_quickest_known_one_no_longer_fits(
    starts: Starts, one_clock: Any, asynchronous: bool, method: str
) -> None:
    starts.keyed("nimble")
    _late(asynchronous, method, one_clock, 1, provider="nimble", effort="max")  # 59 s left, and its low takes 58.4 s
    assert starts.log == [("nimble", "max")]
    with pytest.raises(BudgetExceededError) as raised:
        _late(asynchronous, method, one_clock, 2, provider="nimble", effort="max")  # 58 s left
    assert starts.log == [("nimble", "max")]
    _assert_reasons(raised.value.skipped, {"nimble": 58.4})


@MODES
@EVERY_METHOD
def test_every_reason_gives_the_time_left_with_the_same_figure(
    starts: Starts, one_clock: Any, asynchronous: bool, method: str, options: dict[str, Any]
) -> None:
    slow = ("nimble", "parallel", "linkup")
    starts.keyed(*slow)
    with pytest.raises(BudgetExceededError) as raised:
        _late(asynchronous, method, one_clock, 30.349, **options)  # 29.651 s left
    assert starts.log == []
    reasons = raised.value.skipped
    assert set(reasons) == {f"research:{name}" for name in slow}
    left = [{number for number in numbers(reason) if round(number, 1) == 29.7} for reason in reasons.values()]
    assert len(left[0]) == 1 and left == [left[0]] * len(slow), reasons
