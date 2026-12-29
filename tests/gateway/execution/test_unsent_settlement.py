"""A call every backend refused unsent, when the store cannot settle it: a billed one leaves its claim uncertain."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.exc import OperationalError
from tests.candidates_helpers import Shown
from tests.gateway.execution.conftest import WIDE, Rig, new_id, search
from tests.gateway.execution.test_paid_decisions import _refuse_unsent, decider  # noqa: F401 - a fixture

from web_router.exceptions_typed import InvalidParameterError
from web_router_gateway.execution import ExecutionCode, ExecutionError, settlement
from web_router_gateway.requests import ClaimCode, ClaimError


def _store_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    def release(*_: Any, **__: Any) -> None:
        raise OperationalError("release", {}, Exception("the store is down"))

    monkeypatch.setattr(settlement, "release", release)


async def test_a_billed_decision_the_store_cannot_settle_leaves_the_claim_uncertain(
    rig: Rig,
    decider: Shown,  # noqa: F811 - the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _refuse_unsent(monkeypatch)
    _store_fails(monkeypatch)
    with pytest.raises(ExecutionError) as failed:
        await rig.executor().run(WIDE, search("call"), request_id=new_id(), retry_key="once")
    with pytest.raises(ClaimError) as retried:  # its charge is not known: not "already completed"
        await rig.executor().run(WIDE, search("call"), request_id=new_id(), retry_key="once")

    assert failed.value.code is ExecutionCode.SETTLEMENT_UNAVAILABLE and len(decider.reqs) == 1
    assert retried.value.code is ClaimCode.OUTCOME_UNCERTAIN


async def test_an_unsent_call_with_no_decision_frees_its_claim_when_the_store_fails(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _refuse_unsent(monkeypatch)
    _store_fails(monkeypatch)
    for _ in range(2):  # the retry runs again: nothing was sent or billed, and the holds are left to recovery
        with pytest.raises(InvalidParameterError):
            await rig.executor().run(WIDE, search("call"), request_id=new_id(), retry_key="once")
    assert "could not settle the holds of a call that was not sent" in caplog.text
