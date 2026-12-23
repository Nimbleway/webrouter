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
    return Held(rid, state, charged, assumed, ("reserve", "settle"))


def _trace(calls: tuple[Call, ...], held: tuple[Held, ...]) -> Trace:
    return Trace("q", KID, calls, held)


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
            _trace((_call(1),), (Held("r1", "settled", 2000, False, ("settle", "settle")),)),
            "settled more than once",
        ),
        (_trace((_call(1),), (_held("r1", state="held"),)), "left open"),
    ],
)
def test_each_violation_is_flagged(trace: Trace, expected: str) -> None:
    assert any(expected in problem for problem in violations([trace], ALLOWED))
