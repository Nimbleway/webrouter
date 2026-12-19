"""How the library's decision record is projected onto a call record: the answering attempt, hops and estimates."""

from __future__ import annotations

import pytest

from web_router import DecisionRecord
from web_router_gateway.storage.events import project
from web_router_gateway.storage.events.decision import UNCLASSIFIED


def test_when_every_attempt_failed_nothing_is_selected() -> None:
    decision = DecisionRecord(
        merged=["search:tavily", "search:exa"],
        hops=[{"id": "search:tavily", "error": "502"}, {"id": "search:exa", "error": "TimeoutError"}],
        attempts=[{"id": "search:tavily"}, {"id": "search:exa"}],
    )
    call = project(decision)
    assert (call.selected_backend, call.answered_position) == (None, None)
    assert [(a.outcome, a.error_class) for a in call.attempts] == [("failed", "502"), ("failed", "TimeoutError")]


@pytest.mark.parametrize("ran", [-1, 2])
def test_a_position_outside_the_candidates_selects_nothing(ran: int) -> None:
    call = project(DecisionRecord(merged=["search:tavily", "search:exa"], ran=ran))
    assert (call.selected_backend, call.answered_position) == (None, None)


def test_an_empty_answer_moved_past_is_empty_not_failed() -> None:
    decision = DecisionRecord(
        merged=["search:you-mcp", "search:exa"],
        ran=1,
        hops=[{"id": "search:you-mcp", "error": None}],
        attempts=[{"id": "search:you-mcp"}, {"id": "search:exa"}],
    )
    assert [a.outcome for a in project(decision).attempts] == ["empty", "answered"]


def test_a_vendor_mode_comes_from_the_candidate_or_the_attempt() -> None:
    decision = DecisionRecord(
        merged=["extract:nimble:render"],
        ran=0,
        attempts=[{"id": "extract:nimble:render"}, {"id": "extract:nimble", "mode": "fast"}],
    )
    call = project(decision)
    assert (call.selected_backend, call.selected_mode) == ("nimble", "render")
    assert [(a.provider, a.mode) for a in call.attempts] == [("nimble", "render"), ("nimble", "fast")]


def test_values_that_are_not_codes_are_dropped_not_refused() -> None:
    decision = DecisionRecord(
        decision_id="not an id",
        router="My Router",
        merged=["search:Weird Backend"],
        ran=0,
        attempts=[{"id": "search:Weird Backend", "est_cost_usd": float("nan"), "seconds": -1.0}],
        estimated_cost_usd=-0.5,
        router_ms=float("inf"),
    )
    call = project(decision)
    assert (call.decision_id, call.router, call.selected_backend) == (None, None, UNCLASSIFIED)
    assert (call.estimated_micros, call.router_ms) == (None, None)
    (attempt,) = call.attempts
    assert (attempt.provider, attempt.estimated_micros, attempt.latency_ms) == (UNCLASSIFIED, None, None)


def test_estimates_round_up_and_one_too_large_for_its_column_is_dropped() -> None:
    decision = DecisionRecord(estimated_cost_usd=0.0000001, attempts=[{"id": "search:exa", "est_cost_usd": 0.0025}])
    call = project(decision)
    assert (call.estimated_micros, call.attempts[0].estimated_micros) == (1, 2_500)
    huge = project(
        DecisionRecord(estimated_cost_usd=1e30, router_ms=1e300, attempts=[{"id": "search:exa", "seconds": 1e300}])
    )
    assert (huge.estimated_micros, huge.router_ms, huge.attempts[0].latency_ms) == (None, None, None)


def test_an_earlier_attempts_held_answer_is_the_one_marked_answered() -> None:
    decision = DecisionRecord(
        merged=["search:exa", "search:tavily"],
        ran=0,
        hops=[{"id": "search:tavily", "error": "502"}],
        attempts=[{"id": "search:exa"}, {"id": "search:tavily"}],
    )
    assert [(a.provider, a.outcome) for a in project(decision).attempts] == [("exa", "answered"), ("tavily", "failed")]


def test_a_mode_attempts_failure_is_found_under_its_backend() -> None:
    """A failure hop names ``tool:provider``; the mode's attempt then also passes as an empty hop."""
    decision = DecisionRecord(
        merged=["extract:nimble:render", "extract:exa"],
        ran=1,
        hops=[{"id": "extract:nimble", "error": "TimeoutError"}, {"id": "extract:nimble:render", "error": None}],
        attempts=[{"id": "extract:nimble:render", "mode": "render"}, {"id": "extract:exa"}],
    )
    attempts = project(decision).attempts
    assert [(a.provider, a.mode, a.outcome, a.error_class) for a in attempts] == [
        ("nimble", "render", "failed", "TimeoutError"),
        ("exa", None, "answered", None),
    ]


@pytest.mark.parametrize(
    ("hops", "expected"),
    [
        ([("search:exa:fast", None), ("search:exa", "502")], [("empty", None), ("failed", "502")]),
        ([("search:exa", "502"), ("search:exa:fast", "TimeoutError")], [("failed", "502"), ("failed", "TimeoutError")]),
        ([("search:exa", "502"), ("search:exa-pro", None)], [("failed", "502"), ("empty", None)]),
        ([("search:exa", "502"), ("search:exa-pro", None)], [("empty", None)]),
    ],
)
def test_only_a_backend_failure_and_its_modes_empty_hop_are_one_attempt(
    hops: list[tuple[str, str | None]], expected: list[tuple[str, str | None]]
) -> None:
    ran = hops if len(expected) == len(hops) else hops[-1:]
    decision = DecisionRecord(
        hops=[{"id": hop_id, "error": error} for hop_id, error in hops],
        attempts=[{"id": hop_id} for hop_id, _ in ran],
    )
    assert [(a.outcome, a.error_class) for a in project(decision).attempts] == expected


def test_a_skipped_backend_does_not_fail_its_modes_empty_attempt() -> None:
    decision = DecisionRecord(
        merged=["search:exa", "search:exa:fast", "search:tavily"],
        ran=2,
        hops=[{"id": "search:exa", "error": "est. $0.01 > $0.00 left"}, {"id": "search:exa:fast", "error": None}],
        attempts=[{"id": "search:exa:fast", "mode": "fast"}, {"id": "search:tavily"}],
    )
    assert [(a.outcome, a.error_class) for a in project(decision).attempts] == [("empty", None), ("answered", None)]


def test_a_failure_stays_on_its_own_backend_attempt_before_a_mode_attempt() -> None:
    decision = DecisionRecord(
        merged=["search:nimble", "search:nimble:deep", "search:exa"],
        ran=2,
        hops=[{"id": "search:nimble", "error": "500"}, {"id": "search:nimble:deep", "error": None}],
        attempts=[{"id": "search:nimble"}, {"id": "search:nimble:deep", "mode": "deep"}, {"id": "search:exa"}],
    )
    assert [(a.mode, a.outcome, a.error_class) for a in project(decision).attempts] == [
        (None, "failed", "500"),
        ("deep", "empty", None),
        (None, "answered", None),
    ]


def test_a_held_empty_answer_is_the_first_of_its_backends_that_did_not_fail() -> None:
    decision = DecisionRecord(
        merged=["search:exa", "search:tavily"],
        ran=0,
        hops=[
            {"id": "search:exa", "error": "502"},
            {"id": "search:exa", "error": None},
            {"id": "search:tavily", "error": "500"},
        ],
        attempts=[{"id": "search:exa"}, {"id": "search:exa"}, {"id": "search:exa"}, {"id": "search:tavily"}],
    )
    assert [a.outcome for a in project(decision).attempts] == ["failed", "answered", "empty", "failed"]


def test_a_modes_failure_folds_even_when_its_bare_backend_runs_later() -> None:
    decision = DecisionRecord(
        merged=["search:nimble:deep", "search:nimble", "search:exa"],
        ran=2,
        hops=[
            {"id": "search:nimble", "error": "500"},
            {"id": "search:nimble:deep", "error": None},
            {"id": "search:nimble", "error": "502"},
        ],
        attempts=[{"id": "search:nimble:deep", "mode": "deep"}, {"id": "search:nimble"}, {"id": "search:exa"}],
    )
    assert [(a.outcome, a.error_class) for a in project(decision).attempts] == [
        ("failed", "500"),
        ("failed", "502"),
        ("answered", None),
    ]


def test_the_last_attempt_answers_over_an_earlier_empty_one_of_its_backend() -> None:
    decision = DecisionRecord(
        merged=["search:exa", "search:tavily"],
        ran=0,
        hops=[{"id": "search:exa", "error": None}, {"id": "search:tavily", "error": "500"}],
        attempts=[{"id": "search:exa"}, {"id": "search:tavily"}, {"id": "search:exa"}],
    )
    assert [a.outcome for a in project(decision).attempts] == ["empty", "failed", "answered"]


def test_a_skip_takes_no_attempts_place() -> None:
    decision = DecisionRecord(
        merged=["search:tavily", "search:nimble:deep", "search:nimble", "search:exa"],
        ran=3,
        hops=[
            {"id": "search:tavily", "error": "est. $0.01 > $0.00 left"},
            {"id": "search:nimble", "error": "500"},
            {"id": "search:nimble:deep", "error": None},
            {"id": "search:nimble", "error": "502"},
        ],
        attempts=[{"id": "search:nimble:deep", "mode": "deep"}, {"id": "search:nimble"}, {"id": "search:exa"}],
    )
    assert [a.error_class for a in project(decision).attempts] == ["500", "502", None]
