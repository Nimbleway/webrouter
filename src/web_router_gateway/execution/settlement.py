"""Settle a call's hold in one transaction with its spend event, ordered attempts and outbox row.

A store that fails here raises 503 ``settlement_unavailable``: the hold stays, and orphan recovery later charges
it at its estimate.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError

from web_router.routing import AttemptResult
from web_router_gateway.auth import Principal
from web_router_gateway.budgets import estimate_micros, release, settle, settled_micros
from web_router_gateway.execution.constants import ANSWERED, FAILED, MS_PER_SECOND
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.requests import ClaimCode, ClaimError
from web_router_gateway.storage.events import AttemptRecord, CallRecord, sink_for
from web_router_gateway.storage.events.clean import identifier, kept
from web_router_gateway.storage.models import budget_reservations
from web_router_gateway.storage.models.budgets import SETTLED

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Settled:
    """What a call ran: the backend that answered (``None`` when every one failed) and each attempt sent."""

    method: str
    selected: str | None
    results: tuple[AttemptResult, ...]
    held_micros: int
    total_ms: int
    decision_id: str | None = None


def charged_micros(results: Sequence[AttemptResult]) -> int:
    """The call's charge: every attempt's charge, each rounded to the nearest micro-dollar."""
    return sum(settled_micros(Decimal(str(result.charged_usd))) for result in results)


def call_record(principal: Principal, request_id: str, settled: Settled) -> CallRecord:
    """The spend event's call: who made it, what it held, and each attempt in order. Never a query or a URL."""
    attempts = tuple(_attempt(result) for result in settled.results)
    answered = next((n for n, one in enumerate(attempts) if one.outcome == ANSWERED), None)
    return CallRecord(
        request_id=request_id,
        decision_id=kept(identifier, settled.decision_id),
        key_id=principal.kid,
        team_id=principal.team,
        method=settled.method,
        selected_backend=settled.selected,
        answered_position=answered,
        outcome=FAILED if settled.selected is None else ANSWERED,
        estimated_micros=settled.held_micros,
        total_ms=settled.total_ms,
        attempts=attempts,
    )


def _attempt(result: AttemptResult) -> AttemptRecord:
    estimate = None if result.est_cost_usd is None else estimate_micros(Decimal(str(result.est_cost_usd)))
    return AttemptRecord(
        provider=result.provider,
        outcome=ANSWERED if result.error is None else FAILED,
        mode=result.mode,
        error_class=result.error,
        latency_ms=int(result.seconds * MS_PER_SECOND),
        estimated_micros=estimate,
    )


def settle_call(engine: Engine, principal: Principal, request_id: str, settled: Settled) -> None:
    """Settle the hold at the call's charge, or release it when nothing was sent; runs in a thread."""
    sink = sink_for(call_record(principal, request_id, settled))
    try:
        with engine.connect() as connection:
            if settled.results:
                settle(connection, request_id, charged_micros(settled.results), sink=sink)
            else:
                release(connection, request_id, sink=sink)
    except SQLAlchemyError as error:
        raise ExecutionError(ExecutionCode.SETTLEMENT_UNAVAILABLE) from error


def release_quietly(engine: Engine, request_id: str) -> None:
    """Give back the hold of a call that was never sent; a failure leaves it to orphan recovery."""
    try:
        with engine.connect() as connection:
            release(connection, request_id)
    except SQLAlchemyError:
        log.warning("could not release the hold of a call that was not sent", exc_info=True)


def give_back_crashed(engine: Engine, request_id: str) -> None:
    """Give back the hold of a resumed claim's crashed call, which never reached its router.

    Orphan recovery charges an expired hold at its estimate. Once it has, sending the retry would bill the call
    twice, so the retry is refused as already completed. A store that cannot say refuses it with 503.
    """
    try:
        with engine.connect() as connection:
            if release(connection, request_id):
                return
            with connection.begin():
                state = connection.execute(
                    select(budget_reservations.c.state).where(budget_reservations.c.id == request_id)
                ).scalar_one_or_none()
    except SQLAlchemyError as error:
        raise ExecutionError(ExecutionCode.BUDGET_STORE_UNAVAILABLE) from error
    if state == SETTLED:
        raise ClaimError(ClaimCode.ALREADY_COMPLETED, request_id)
