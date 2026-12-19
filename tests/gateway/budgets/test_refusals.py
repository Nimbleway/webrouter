"""The HTTP refusal for each admission outcome, the Retry-After hint and the whole-chain hold."""

from __future__ import annotations

import pytest

from web_router_gateway.budgets import Admission, Outcome, WholeChainHold, refusal
from web_router_gateway.budgets.outcomes import retry_after


def test_a_spent_budget_is_a_402_that_is_not_retried() -> None:
    answer = refusal(Admission(Outcome.BUDGET_EXCEEDED))
    assert answer is not None
    assert (answer.status, answer.code, answer.retryable, answer.headers) == (402, "budget_exceeded", False, {})


def test_held_funds_are_a_429_with_retry_after() -> None:
    answer = refusal(Admission(Outcome.TEMPORARILY_RESERVED, retry_after=7))
    assert answer is not None
    assert (answer.status, answer.code, answer.retryable) == (429, "budget_temporarily_reserved", True)
    assert answer.headers == {"Retry-After": "7"}


@pytest.mark.parametrize("outcome", [Outcome.ADMITTED, Outcome.REPLAYED])
def test_an_admitted_or_replayed_call_is_not_refused(outcome: Outcome) -> None:
    assert refusal(Admission(outcome)) is None


@pytest.mark.parametrize(
    ("expiry", "now", "seconds"),
    [(None, 100, 1), (105, 100, 5), (100, 100, 1), (90, 100, 1), (1000, 100, 30)],
)
def test_retry_after_counts_to_the_first_expiry_between_one_and_thirty_seconds(
    expiry: int | None, now: int, seconds: int
) -> None:
    assert retry_after(expiry, now) == seconds


def test_the_whole_chain_is_held_up_front() -> None:
    assert WholeChainHold().hold_for([300, 500, 200]) == 1000


def test_the_lowest_per_call_cap_limits_the_hold() -> None:
    assert WholeChainHold().hold_for([300, 500, 200], caps=[None, 800, 600]) == 600


def test_a_used_up_cap_holds_nothing() -> None:
    assert WholeChainHold().hold_for([300], caps=[0]) == 0
    assert WholeChainHold().hold_for([300], caps=[-5]) == 0


def test_a_negative_estimate_is_refused() -> None:
    with pytest.raises(ValueError, match="cannot be negative"):
        WholeChainHold().hold_for([300, -1])
