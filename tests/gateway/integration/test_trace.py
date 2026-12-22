"""The trace checker flags each kind of violation on its own, so a clean integration run means something."""

from __future__ import annotations

import pytest

from tests.fixtures.fake_provider.ledger import Call
from tests.gateway.integration.trace import Held, Trace, violations

KID = "kidtrace0001"
ALLOWED = {KID: (frozenset({"vendor-a"}), frozenset({"s1@v1"}))}


def _call(n: int, *, provider: str = "vendor-a", alias: str = "s1@v1", fate: str = "ok") -> Call:
    return Call(n, provider, "search", alias, f"att-{n:04d}", "q", fate, 0.001)


def _held(rid: str, *, charged: int = 1000, state: str = "settled", assumed: bool = False) -> Held:
    return Held(rid, state, 1000, charged, assumed, ("reserve", "settle"))


def _trace(calls: tuple[Call, ...], held: tuple[Held, ...]) -> Trace:
    return Trace("q", KID, calls, held)


def test_a_clean_trace_has_no_violation() -> None:
    assert violations([_trace((_call(1),), (_held("r1"),))], ALLOWED) == []


@pytest.mark.parametrize(
    ("trace", "expected"),
    [
        (_trace((_call(1, provider="vendor-b"),), (_held("r1"),)), "forbidden call"),
        (_trace((_call(1, alias="s2@v1"),), (_held("r1"),)), "forbidden call"),
        (_trace((_call(1), _call(2, fate="lost")), (_held("r1", charged=2000),)), "accepted it more than once"),
        (_trace((_call(1),), (_held("r1"), _held("r2", charged=0))), "billed from more than one dispatch"),
        (
            _trace((_call(1), _call(2, provider="vendor-b")), (_held("r1", assumed=True), _held("r2"))),
            "billed from more than one dispatch",
        ),
        (_trace((_call(1),), (_held("r1", charged=0),)), "charged 0 < confirmed 1000"),
        (
            _trace((_call(1),), (Held("r1", "settled", 1000, 2000, False, ("settle", "settle")),)),
            "settled more than once",
        ),
        (_trace((_call(1),), (_held("r1", state="held"),)), "left open"),
    ],
)
def test_each_violation_is_flagged(trace: Trace, expected: str) -> None:
    assert any(expected in problem for problem in violations([trace], ALLOWED))


@pytest.mark.parametrize(
    "held",
    [
        (_held("r1"), _held("r2", charged=0, assumed=True)),  # an assumed charge beside a real one
        (_held("r1", charged=0), _held("r1:1")),  # a fallback's hold, settled by the same dispatch
    ],
)
def test_holds_of_one_dispatch_are_not_a_double_debit(held: tuple[Held, ...]) -> None:
    assert violations([_trace((_call(1),), held)], ALLOWED) == []
