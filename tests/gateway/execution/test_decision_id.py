"""A call's spend event keeps the routing decision's id, so the bill can be joined to the decision record."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from tests.gateway.execution.conftest import WIDE

from web_router_gateway.execution.dispatch import Call, _settled
from web_router_gateway.execution.settlement import Settled, call_record


@pytest.mark.parametrize(("decision_id", "kept"), [("dec_01HX.7", "dec_01HX.7"), ("not an id!", None), (None, None)])
def test_the_call_record_keeps_a_clean_decision_id(
    decision_id: str | None, kept: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    settled = Settled("search", "vendor-a", (), 1000, 5, decision_id)
    assert call_record(WIDE, "req-1", settled).decision_id == kept
    assert bool(caplog.records) == (decision_id is not None and kept is None)


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (SimpleNamespace(provider="vendor-a", decision=SimpleNamespace(decision_id="dec-1")), "dec-1"),
        (SimpleNamespace(provider="vendor-a", decision=None), None),
        (None, None),
    ],
)
def test_settling_reads_the_decision_id_from_the_response(response: object, expected: str | None) -> None:
    holds = SimpleNamespace(hold=SimpleNamespace(micros=1000))
    settled = _settled(Call("search", {"query": "q"}, "auto"), response, [], holds, 0.0)  # type: ignore[arg-type]
    assert settled.decision_id == expected
