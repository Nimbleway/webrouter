"""What a call record accepts, and how the library's decision record is projected onto one."""

from __future__ import annotations

from typing import Any

import pytest

from web_router import DecisionRecord
from web_router_gateway.storage.events import AttemptRecord, CallRecord, project
from web_router_gateway.storage.events.decision import UNCLASSIFIED


def test_a_uuid_is_an_identifier_and_a_sha1_or_longer_hash_is_not() -> None:
    assert CallRecord(decision_id="8f14e45fceea167a5a36dedd4bea2543").decision_id
    with pytest.raises(ValueError, match="decision_id"):
        CallRecord(decision_id="a" * 40)


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"estimated_micros": -1}, "estimated_micros"),
        ({"total_ms": True}, "total_ms"),
        ({"router_ms": 1.5}, "router_ms"),
        ({"answered_position": -1}, "answered_position"),
        ({"router_timeout": "yes"}, "router_timeout"),
        ({"method": 7}, "method"),
        ({"method": "Search"}, "method"),
        ({"domains": ("example.com", "example.com")}, "domains"),
        ({"domains": ("localhost",)}, "domain"),
        ({"domains": ("Example.com",)}, "domain"),
        ({"domains": ("user@example.com",)}, "domain"),
        ({"domains": ("example.com:8080",)}, "domain"),
        ({"domains": (None,)}, "domain"),
        ({"attempts": ("tavily",)}, "attempts"),
    ],
)
def test_a_call_record_refuses_what_its_columns_cannot_hold(changes: dict[str, Any], field: str) -> None:
    with pytest.raises(ValueError, match=field):
        CallRecord(**changes)


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"provider": "tavily search"}, "provider"),
        ({"error_class": "timed out"}, "error_class"),
        ({"reported_micros": -5}, "reported_micros"),
        ({"credential_id": "c" * 65}, "credential_id"),
    ],
)
def test_an_attempt_record_refuses_free_text_and_negative_money(changes: dict[str, Any], field: str) -> None:
    values: dict[str, Any] = {"provider": "tavily", "outcome": "failed", **changes}
    with pytest.raises(ValueError, match=field):
        AttemptRecord(**values)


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


def test_estimates_round_up_to_the_micro_dollar() -> None:
    decision = DecisionRecord(estimated_cost_usd=0.0000001, attempts=[{"id": "search:exa", "est_cost_usd": 0.0025}])
    call = project(decision)
    assert (call.estimated_micros, call.attempts[0].estimated_micros) == (1, 2_500)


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
    ],
)
def test_only_a_backend_failure_and_its_modes_empty_hop_are_one_attempt(
    hops: list[tuple[str, str | None]], expected: list[tuple[str, str | None]]
) -> None:
    decision = DecisionRecord(
        hops=[{"id": hop_id, "error": error} for hop_id, error in hops],
        attempts=[{"id": hop_id} for hop_id, _ in hops],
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
