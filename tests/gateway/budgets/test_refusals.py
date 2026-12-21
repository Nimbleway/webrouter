"""The HTTP refusal for each admission outcome, the Retry-After hint and the per-attempt hold."""

from __future__ import annotations

import pytest

from web_router_gateway.budgets import Admission, Outcome, PerAttemptHold, Refusal, refusal
from web_router_gateway.budgets.outcomes import retry_after


def test_a_spent_budget_is_a_402_and_held_funds_a_429() -> None:
    assert refusal(Admission(Outcome.BUDGET_EXCEEDED)) == Refusal(402)
    assert refusal(Admission(Outcome.TEMPORARILY_RESERVED, retry_after=7)) == Refusal(429)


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


def test_only_the_attempt_about_to_run_is_held() -> None:
    assert PerAttemptHold().hold_for([300, 500, 200]) == 300
    assert PerAttemptHold().hold_for([]) == 0


def test_the_lowest_per_call_cap_limits_the_hold() -> None:
    assert PerAttemptHold().hold_for([300, 500, 200], caps=[None, 280, 250]) == 250


def test_a_used_up_cap_holds_nothing() -> None:
    assert PerAttemptHold().hold_for([300], caps=[0]) == 0
    assert PerAttemptHold().hold_for([300], caps=[-5]) == 0


def test_a_negative_estimate_is_refused() -> None:
    with pytest.raises(ValueError, match="cannot be negative"):
        PerAttemptHold().hold_for([300, -1])
