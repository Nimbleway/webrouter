"""Each attempt holds its own price just before it is sent, and a refused hold stops the chain.

``vendor-a`` costs 0.001 and ``vendor-b`` 0.002, so a team budget of 0.0015 admits ``vendor-a``'s hold and
refuses the fallback's once ``vendor-a`` fails.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.execution.conftest import TEAM, WIDE, Rig, config, new_id, search

from web_router.routing import Attempt, AttemptResult
from web_router.types import SearchRequest
from web_router_gateway.execution import ExecutionCode, ExecutionError
from web_router_gateway.execution.attempt_holds import AttemptHolds
from web_router_gateway.execution.grants import Grant
from web_router_gateway.execution.hold import Hold
from web_router_gateway.storage.models import budget_reservations, request_claim

PRICES = {"search:a": 1000, "search:b": 3000}
GRANTED = Grant("shared").admit


def attempt(provider: str) -> Attempt:
    return Attempt(tool="search", provider=provider, request=SearchRequest(query="q"))


def result(provider: str) -> AttemptResult:
    return AttemptResult(
        id=f"search:{provider}", tool="search", provider=provider, mode=None,
        charged_usd=0.001, est_cost_usd=0.001, seconds=0.1, error=None,
    )  # fmt: skip


def holds(reserved: list[tuple[str, int]], refuse: ExecutionError | None = None) -> AttemptHolds:
    def reserve(reservation_id: str, micros: int, now: datetime) -> None:
        reserved.append((reservation_id, micros))
        if refuse is not None:
            raise refuse

    return AttemptHolds(Hold(1000, None, PRICES), "rid", reserve, GRANTED, lambda _: None, reserve)


def test_fallbacks_together_stay_within_the_per_call_cap() -> None:
    reserved: list[tuple[str, int]] = []

    def record(*one: object) -> None:
        reserved.append(one[:2])  # type: ignore[arg-type]

    capped = AttemptHolds(Hold(1000, None, PRICES, cap_micros=3500), "rid", record, GRANTED, lambda _: None, record)
    assert capped.before(attempt("a")) and not capped.before(attempt("b"))
    assert reserved == []


def test_a_dearer_first_attempt_grows_the_first_hold_instead_of_taking_a_second() -> None:
    reserved: list[tuple[str, int]] = []
    taken = holds(reserved)
    assert taken.before(attempt("b"))
    assert reserved == [("rid", 3000)]
    assert [(one.id, one.micros, len(results)) for one, results in taken.split((result("b"),))] == [("rid", 3000, 1)]


def test_once_a_hold_is_refused_every_later_attempt_is_passed_over_unheld() -> None:
    reserved: list[tuple[str, int]] = []
    taken = holds(reserved, refuse=ExecutionError(ExecutionCode.BUDGET_EXCEEDED))
    assert taken.before(attempt("a")) and not taken.before(attempt("b")) and not taken.before(attempt("b"))
    assert taken.refused is not None and taken.refused.code is ExecutionCode.BUDGET_EXCEEDED
    assert "earlier attempts were sent and billed" in taken.refused.message
    assert reserved == [("rid:1", 3000)]


def test_a_hold_refused_before_any_attempt_still_says_nothing_was_sent() -> None:
    taken = holds([], refuse=ExecutionError(ExecutionCode.BUDGET_EXCEEDED))
    assert not taken.before(attempt("b"))
    assert taken.refused is not None and taken.refused.message.endswith("nothing was sent")


def test_two_attempts_of_one_backend_each_settle_their_own_hold() -> None:
    reserved: list[tuple[str, int]] = []
    taken = holds(reserved)
    assert taken.before(attempt("a")) and taken.before(attempt("a"))
    split = taken.split((result("a"), result("a")))
    assert [(one.id, len(results)) for one, results in split] == [("rid", 1), ("rid:1", 1)]


async def test_a_refused_fallback_hold_stops_the_chain_with_402(rig: Rig, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.fail(503))
    gateway = config(teams=[{"id": TEAM, "budgets": [{"limit_usd": 0.0015, "period": "day"}]}])
    request_id = new_id()
    with pytest.raises(ExecutionError) as refused:
        await rig.executor(gateway).run(WIDE, search("call"), request_id=request_id, retry_key="fallback")

    assert (refused.value.status, refused.value.code) == (402, ExecutionCode.BUDGET_EXCEEDED)
    assert "nothing was sent" not in refused.value.message
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-a"]
    with rig.engine.connect() as connection, connection.begin():
        states = dict(connection.execute(select(budget_reservations.c.id, budget_reservations.c.state)).all())
        status = connection.execute(select(request_claim.c.status_code)).scalar_one()
    assert states == {request_id: "settled"} and status == 402


async def test_max_is_refused_before_anything_is_held(rig: Rig, vendor: FakeVendor) -> None:
    with pytest.raises(ExecutionError) as refused:
        await rig.executor().run(WIDE, search("call", provider="max"), request_id=new_id())
    assert refused.value.code is ExecutionCode.VENDOR_NOT_ALLOWED and not vendor.ledger.calls
