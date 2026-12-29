"""A call's decision holds: each its own, within the per-call cap, renewed with the call, and none after it settles."""

from __future__ import annotations

import contextlib
from datetime import datetime
from types import SimpleNamespace
from typing import cast

import pytest
from sqlalchemy import Engine, create_engine
from tests.gateway.execution.conftest import WIDE

from web_router.routing import Attempt
from web_router.types import SearchRequest
from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant, attempt_holds
from web_router_gateway.execution.attempt_holds import AttemptHolds
from web_router_gateway.execution.hold import Hold
from web_router_gateway.execution.settlement import Settled, settle_unsent

PRICE = 0.0005


def _attempt_holds(reserved: list[str], refuse: ExecutionCode | None = None, cap: int | None = None) -> AttemptHolds:
    def reserve(reservation_id: str, micros: int, _now: datetime) -> None:
        if refuse is not None:
            raise ExecutionError(refuse)
        reserved.append(f"{reservation_id}={micros}")

    hold = Hold(1000, None, {"search:a": 1000}, cap_micros=cap)

    def give_back(reservation_id: str) -> None:
        reserved.append(f"{reservation_id} given back")

    return AttemptHolds(hold, "rid", reserve, Grant("shared").admit, give_back, reserve)


def test_each_decision_takes_its_own_hold_and_is_renewed_with_the_call(monkeypatch: pytest.MonkeyPatch) -> None:
    reserved: list[str] = []
    holds = _attempt_holds(reserved)
    assert holds.decide(PRICE) and holds.decide(PRICE)
    renewed: list[str] = []
    monkeypatch.setattr(attempt_holds, "renew", lambda _connection, one, _expires: renewed.append(one))

    attempt_holds.renew_holds(cast(Engine, SimpleNamespace(connect=contextlib.nullcontext)), holds)

    assert reserved == ["rid:decision:0=500", "rid:decision:1=500"]
    assert renewed == ["rid", "rid:decision:0", "rid:decision:1"]


@pytest.mark.parametrize("code", [ExecutionCode.BUDGET_EXCEEDED, ExecutionCode.BUDGET_STORE_UNAVAILABLE])
def test_a_decision_the_ledger_refuses_is_not_kept_and_says_why(caplog: pytest.LogCaptureFixture, code: str) -> None:
    holds = _attempt_holds([], refuse=ExecutionCode(code))
    assert not holds.decide(PRICE) and holds.decisions == []
    assert f"routing decision not held: {code}" in caplog.text


def test_a_decision_must_leave_the_cheapest_backend_room_under_the_per_call_cap(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    holds = _attempt_holds([], cap=1600)
    vendor_a = Attempt(tool="search", provider="a", request=SearchRequest(query="q"))
    assert holds.decide(PRICE) is not None, "500, then vendor-a's 1000, fits 1600"
    assert holds.decide(PRICE) is not None, "the first is held but not asked yet: it does not count"
    holds.decisions[0].attempt = "decided"
    assert holds.could_run(vendor_a) and holds.decide(PRICE) is None  # 500 asked + 500 + 1000 is past 1600
    assert "routing decision not held: per_call_cap" in caplog.text
    holds.decisions[1].attempt = "decided"
    assert not holds.could_run(vendor_a)  # an attempt counts asked decisions too: 1000 asked + 1000 is past 1600


def test_a_decision_held_after_the_call_settled_is_given_back(caplog: pytest.LogCaptureFixture) -> None:
    reserved: list[str] = []
    caplog.set_level("INFO")
    holds = _attempt_holds(reserved)
    assert holds.close() == []
    assert holds.decide(PRICE) is None and holds.decisions == []
    assert reserved == ["rid:decision:0=500", "rid:decision:0 given back"]
    assert "routing decision not held: call_settled" in caplog.text


def test_decisions_a_broken_store_cannot_settle_are_left_to_recovery(caplog: pytest.LogCaptureFixture) -> None:
    holds = _attempt_holds([])
    holds.decide(PRICE)
    gone = create_engine("sqlite:////nonexistent-folder/gateway.sqlite3")
    settle_unsent(gone, WIDE, "rid", Settled("search", None, (), 1000, 0), holds)  # does not raise
    assert "could not settle the holds" in caplog.text


def test_decisions_in_flight_at_once_each_take_their_own_hold() -> None:
    reserved: list[str] = []
    holds = _attempt_holds(reserved)
    first = holds._reserve

    def overlapping(reservation_id: str, micros: int, now: datetime) -> None:
        holds._reserve = first  # a second decider is asked while the first hold is still being taken
        assert holds.decide(PRICE) is not None
        first(reservation_id, micros, now)

    holds._reserve = overlapping
    assert holds.decide(PRICE) is not None
    assert reserved == ["rid:decision:1=500", "rid:decision:0=500"]
