"""The $10 window: twenty $0.50 holds fill it while $0.20 is spent, and 429 stays apart from 402."""

from __future__ import annotations

from benchmarks.gateway.stores import Ledger

from benchmarks.gateway import ten_dollar


def test_cent_actuals_fill_the_window_with_holds_and_every_429_is_false(ledger: Ledger) -> None:
    result = ten_dollar.run(ledger, 0.01, "store")

    assert result["first_wave"] == {
        "answered": 20,
        "refused_429": 20,
        "refused_402": 0,
        "false_refusals": 20,
        "spent_usd": 0.2,
    }
    # $0.20 spent leaves $9.80: nineteen $0.50 holds fit, the twentieth is refused again, falsely.
    assert result["retry_wave"] == {
        "answered": 19,
        "refused_429": 1,
        "refused_402": 0,
        "false_refusals": 1,
        "spent_usd": 0.39,
    }
    assert result["left_reserved"] == 0
    assert result["audit_problems"] == []


def test_a_spent_window_answers_402_to_every_retry_and_none_is_false(ledger: Ledger) -> None:
    result = ten_dollar.run(ledger, 0.50, "store")

    assert result["first_wave"]["refused_429"] == 20
    assert result["first_wave"]["false_refusals"] == 0, "the twenty answered calls spent the whole $10"
    assert result["retry_wave"] == {
        "answered": 0,
        "refused_429": 0,
        "refused_402": 20,
        "false_refusals": 0,
        "spent_usd": 10.0,
    }
    assert result["audit_problems"] == []
