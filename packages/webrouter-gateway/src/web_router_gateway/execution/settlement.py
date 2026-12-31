"""Settle each hold of a call in one transaction with its spend event, ordered attempts and outbox row.

A store that fails here raises 503 ``settlement_unavailable``: a hold not yet settled stays, and orphan recovery
later charges it at its estimate. A priced router's decision is charged its price once it was asked, whatever
became of the vendor attempts after it.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from sqlalchemy import Connection, Engine, select
from sqlalchemy.exc import SQLAlchemyError

from web_router.routing import AttemptResult
from web_router_gateway.auth import Principal
from web_router_gateway.budgets import estimate_micros, release, settle, settled_micros
from web_router_gateway.execution.attempt_holds import AttemptHolds, Taken
from web_router_gateway.execution.constants import ANSWERED, DECIDED, FAILED, MS_PER_SECOND
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.requests import ClaimCode, ClaimError
from web_router_gateway.storage.events import AttemptRecord, CallRecord, record, sink_for
from web_router_gateway.storage.events.clean import identifier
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


def charged_micros(results: Sequence[AttemptResult], flat: int = 0) -> int:
    """The call's charge: every attempt's charge, each rounded to the nearest micro-dollar.

    An attempt to a backend with no known price whose answer stated no cost is billed ``flat``, the policy's price.
    """
    return sum(_charged(result, flat) for result in results)


def _charged(result: AttemptResult, flat: int) -> int:
    charged = settled_micros(Decimal(str(result.charged_usd)))
    return flat if result.est_cost_usd is None and charged == 0 else charged


def call_record(principal: Principal, request_id: str, settled: Settled) -> CallRecord:
    """The spend event's call: who made it, what it held, and each attempt in order. Never a query or a URL."""
    attempts = tuple(_attempt(result) for result in settled.results)
    answered = next((n for n, one in enumerate(attempts) if one.outcome == ANSWERED), None)
    return CallRecord(
        request_id=request_id,
        decision_id=_decision(settled.decision_id),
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


def _decision(value: str | None) -> str | None:
    """The routing decision's id, or ``None`` when it is not one the event store keeps."""
    try:
        return identifier(value, "decision_id")
    except ValueError:
        log.warning("a routing decision id the event store refuses was left off the spend event")
        return None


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


def settle_call(engine: Engine, principal: Principal, request_id: str, settled: Settled, holds: AttemptHolds) -> None:
    """Settle each attempt's hold at that attempt's charge, and release each hold never sent; runs in a thread.

    Every hold posts its own spend event, with the attempts it covers, under the call's request id.
    """
    try:
        with engine.connect() as connection:
            for taken, results in holds.split(settled.results):
                _settle_hold(
                    connection, principal, request_id, _part(settled, taken, results), taken, holds.hold.flat_micros
                )
            _settle_decisions(connection, principal, request_id, settled, holds)
    except SQLAlchemyError as error:
        raise ExecutionError(ExecutionCode.SETTLEMENT_UNAVAILABLE) from error


def settle_unsent(engine: Engine, principal: Principal, request_id: str, settled: Settled, holds: AttemptHolds) -> bool:
    """For a call that sent no vendor attempt: give back each vendor hold and charge each decision asked.

    Returns whether it was stored; a failure is logged and leaves the holds to orphan recovery.
    """
    try:
        with engine.connect() as connection:
            for taken in holds.taken:
                release(connection, taken.id, sink=record)
            _settle_decisions(connection, principal, request_id, settled, holds)
    except SQLAlchemyError:
        log.warning("could not settle the holds of a call that was not sent", exc_info=True)
        return False
    return True


def decided(holds: AttemptHolds) -> int:
    """What the call's asked decisions are charged."""
    return sum(one.micros for one in holds.decisions if one.attempt is not None)


def _settle_decisions(
    connection: Connection, principal: Principal, request_id: str, settled: Settled, holds: AttemptHolds
) -> None:
    """Charge each decision asked its price, under its own spend event, and give back one never asked."""
    for taken in holds.close():
        sink = sink_for(replace(call_record(principal, request_id, _part(settled, taken, ())), outcome=DECIDED))
        if taken.attempt is None:
            release(connection, taken.id, sink=sink)
        else:
            settle(connection, taken.id, taken.micros, sink=sink)


def _part(settled: Settled, taken: Taken, results: tuple[AttemptResult, ...]) -> Settled:
    """The share of ``settled`` one hold covers: its attempts, its amount, and the answer if one of them gave it."""
    answered = any(result.error is None for result in results)
    return replace(settled, selected=settled.selected if answered else None, results=results, held_micros=taken.micros)


def _settle_hold(
    connection: Connection, principal: Principal, request_id: str, part: Settled, taken: Taken, flat: int
) -> None:
    sink = sink_for(call_record(principal, request_id, part))
    if part.results:
        settle(connection, taken.id, charged_micros(part.results, flat), sink=sink)
    else:
        release(connection, taken.id, sink=sink)


def release_quietly(engine: Engine, request_id: str) -> None:
    """Give back the hold of a call that was never sent; a failure leaves it to orphan recovery."""
    try:
        with engine.connect() as connection:
            release(connection, request_id, sink=record)
    except SQLAlchemyError:
        log.warning("could not release the hold of a call that was not sent", exc_info=True)


def give_back_crashed(engine: Engine, request_id: str) -> None:
    """Give back the hold of a resumed claim's crashed call, which never reached its router.

    Orphan recovery charges an expired hold at its estimate, assumed. While that charge is unverified it is corrected
    to zero and the retry is sent. Once the hold settled normally or its charge was verified, sending the retry would
    bill the call twice, so it is refused as already completed. A store that cannot say refuses it with 503.
    """
    try:
        with engine.connect() as connection:
            if release(connection, request_id, sink=record):
                return
            with connection.begin():
                state = connection.execute(
                    select(budget_reservations.c.state).where(budget_reservations.c.id == request_id)
                ).scalar_one_or_none()
    except SQLAlchemyError as error:
        raise ExecutionError(ExecutionCode.BUDGET_STORE_UNAVAILABLE) from error
    if state == SETTLED:
        raise ClaimError(ClaimCode.ALREADY_COMPLETED, request_id)
