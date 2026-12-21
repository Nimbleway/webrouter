"""Both hold strategies, replaying hand-made traces: what each attempt costs, and what a refusal stops."""

from __future__ import annotations

import pytest
from benchmarks.gateway.measure import Cell, measure
from benchmarks.gateway.stores import Ledger
from benchmarks.gateway.trace import CHAIN, PROFILES, Attempt, Call, Trace, generate

HALF = 500_000
"""A $0.50 list price, in micro-dollars."""
ROOMY = 10**12


def _attempt(provider: str, fate: str, actual: float = 0.01) -> Attempt:
    return Attempt(provider, fate, HALF, actual, 0.0)


def _trace(*calls: tuple[Attempt, ...]) -> Trace:
    planned = tuple(Call(f"q{i}", attempts) for i, attempts in enumerate(calls))
    return Trace("hand-made", CHAIN, dict.fromkeys(CHAIN, HALF), planned)


def _run(ledger: Ledger, strategy: str, trace: Trace, limit: int, workers: int = 1) -> dict:
    return measure(ledger, Cell("store", strategy, workers, trace, limit))


@pytest.mark.parametrize("strategy", ["whole_chain", "per_attempt"])
def test_each_attempt_costs_what_the_gateway_can_tell(ledger: Ledger, strategy: str) -> None:
    trace = _trace(
        (_attempt("vendor-a", "fail"), _attempt("vendor-b", "disconnect"), _attempt("vendor-c", "ok")),
        (_attempt("vendor-a", "lost"), _attempt("vendor-b", "ok")),
    )

    row = _run(ledger, strategy, trace, ROOMY)

    # A 503 costs nothing; a dropped connection the $0.50 estimate, billed or not; an answer its $0.01.
    assert row["spent_usd"] == pytest.approx(0.50 + 0.01 + 0.50 + 0.01)
    assert row["vendor_billed_usd"] == pytest.approx(0.03), "only the lost attempt and the two answers billed"
    assert (row["answered"], row["attempts"], row["left_reserved"], row["audit_problems"]) == (2, 5, 0, [])
    assert row["holds"] == {"whole_chain": 2, "per_attempt": 5}[strategy]
    assert row["holds_released"] == {"whole_chain": 0, "per_attempt": 1}[strategy], "the 503's hold is let go"


def test_a_refused_attempt_hold_stops_the_chain_with_a_false_402(ledger: Ledger) -> None:
    trace = _trace((_attempt("vendor-a", "disconnect"), _attempt("vendor-b", "ok")))

    row = _run(ledger, "per_attempt", trace, 600_000)

    # The drop is charged $0.50; the next $0.50 hold no longer fits, though the answer would bill $0.01.
    assert (row["attempts"], row["refused_402"], row["false_refusals"]) == (1, 1, 1)
    assert row["holds"] == 1, "the refused hold wrote no ledger row"
    assert row["spent_usd"] == pytest.approx(0.50)


def test_a_whole_chain_hold_adds_up_every_backend_it_could_try(ledger: Ledger) -> None:
    trace = _trace((_attempt("vendor-a", "ok"),))

    row = _run(ledger, "whole_chain", trace, 600_000)

    # Three $0.50 backends make a $1.50 hold: over a $0.60 window, so 402, for a call that bills $0.01.
    assert (row["attempts"], row["refused_402"], row["false_refusals"], row["spent_usd"]) == (0, 1, 1, 0.0)
    assert row["holds"] == 0, "the refused whole-chain hold wrote no ledger row"
    assert _run(ledger, "per_attempt", trace, 600_000)["answered"] == 1


def test_every_strategy_and_concurrency_replays_the_same_bills(ledger: Ledger) -> None:
    trace = generate(PROFILES["accurate"], 40, 0.0, seed=7)
    rows = [_run(ledger, s, trace, ROOMY, workers) for s in ("whole_chain", "per_attempt") for workers in (1, 4)]

    seen = {(r["answered"], r["failed"], r["attempts"], r["vendor_billed_usd"], r["spent_usd"]) for r in rows}
    assert len(seen) == 1, seen
    assert rows[0]["spent_usd"] == pytest.approx(trace.owed_micros() / 1_000_000)
