"""Send one call through its leased router, holding each attempt as it starts, then settle before answering."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Iterable
from dataclasses import dataclass, field, replace
from typing import Any, cast

from sqlalchemy import Engine

from web_router import AsyncWebRouter, WebRouterError
from web_router.routing import AttemptResult, attempt_hooks
from web_router.routing.attempts import CallRoute, call_route
from web_router_gateway.auth import Principal
from web_router_gateway.execution.attempt_holds import AttemptHolds
from web_router_gateway.execution.constants import DECISION_BILLED, LIVE_DATA, MS_PER_SECOND, UNSENT
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.settlement import Settled, decided, settle_call, settle_unsent
from web_router_gateway.requests import ClaimError, NotSent
from web_router_gateway.routing import deciding
from web_router_gateway.storage.events.clean import identifier

HTTP_OK, HTTP_BAD_REQUEST, HTTP_BAD_GATEWAY = 200, 400, 502

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Call:
    """One paid call: a method, its parameters as the library's method takes them, and the backend asked for."""

    method: str
    params: dict[str, Any]
    provider: str
    shown: dict[str, Any] = field(default_factory=dict)
    """Choices that shape the answer but are never sent, such as REST's ``include_raw``: a retry must repeat them."""

    hints: frozenset[str] = frozenset()
    """Options the call may run without when no usable vendor takes them; none by default, as on REST."""

    def without(self, names: Iterable[str]) -> Call:
        """This call with none of ``names`` set."""
        left = {name: value for name, value in self.params.items() if name not in set(names)}
        return replace(self, params=left)

    def inputs(self) -> dict[str, Any]:
        """Everything a retry must repeat, as the request digest signs it."""
        return {"method": self.method, "provider": self.provider, "params": self.params, "shown": self.shown}


@dataclass(frozen=True)
class Dispatched:
    """A call that ran and was settled: its response (``None`` when every backend failed) and its bill."""

    response: Any
    settled: Settled


@dataclass
class Sent:
    """Whether a call on ``credential_set`` was handed to its router: one never handed over gives its hold back.

    ``refused`` is set instead when a resumed claim's crashed call was billed, so this call sends nothing, or to
    the refusal of a request every backend refused unsent after its routing decision was billed.
    """

    credential_set: str
    started: bool = False
    refused: ClaimError | WebRouterError | None = None


async def dispatch(
    engine: Engine,
    principal: Principal,
    router: AsyncWebRouter,
    call: Call,
    holds: AttemptHolds,
    sent: Sent,
    request_id: str,
    call_seconds: float,
) -> tuple[Dispatched, int]:
    """Run ``call`` for at most ``call_seconds`` (a live data run, as long as its backend allows) and settle it.

    Returns the result and the status ``paid_call`` records for its claim.

    A hold the ledger refused stops the chain: once what ran is settled, the call answers with that refusal, or
    with an earlier attempt's answer if the router kept one.
    """
    sent.started = True
    results: list[AttemptResult] = []
    started = time.monotonic()
    response = None
    with (
        attempt_hooks(on_result=results.append),
        call_route(CallRoute(before_attempt=holds.before, could_run=holds.could_run)),
        deciding(holds.decide),
    ):
        try:
            # a run's cost cap is its attempt hold, and its backend bounds its time
            capped = {} if call.method == LIVE_DATA else {"budget": holds.hold.cap, "timeout": call_seconds}
            response = await getattr(router, call.method)(**call.params, provider=call.provider, **capped)
        except WebRouterError as error:
            # every backend refused the request unsent, or a hold was refused before any attempt or decider ran
            cause = error if unsent(results) else holds.refused if not holds.sent() else None
            if cause is not None:
                done = _settled(call, None, results, holds, started)
                stored = asyncio.to_thread(settle_unsent, engine, principal, request_id, done, holds)
                return _unsent(Dispatched(None, done), holds, sent, error, cause, await outliving_cancels(stored))
            response = None  # failed, timed out or stopped by a cap or a hold: settled below
        except BaseException:
            await _settle_anyway(engine, principal, request_id, _settled(call, None, results, holds, started), holds)
            raise
    settled = _settled(call, response, results, holds, started)
    # Before settling, so a store that fails here still leaves the reason logged.
    log_failures(request_id, sent.credential_set, settled, holds.refused)
    await asyncio.shield(asyncio.to_thread(settle_call, engine, principal, request_id, settled, holds))
    if response is not None:
        return Dispatched(response, settled), HTTP_OK
    return Dispatched(None, settled), HTTP_BAD_GATEWAY if holds.refused is None else holds.refused.status


def log_failures(request_id: str, credential_set: str, settled: Settled, stopped: ExecutionError | None = None) -> None:
    """Tell the operator which backends failed, how and on which set, so a refused key reads apart from an outage.

    A call no backend answered is a warning, naming the budget hold that stopped its chain if one did; failed
    attempts a fallback made up for are info. Each attempt is named by its backend and its label alone: no key,
    URL, header or text the backend sent. Only a call that ends is logged: one cancelled by a stop is not.
    """
    failed = ", ".join(f"{r.provider}={_label(r.error)}" for r in settled.results if r.error is not None)
    if settled.selected is None:
        why = "" if stopped is None else f"; stopped by {stopped.code.value}"
        text = "request %s, credential set %s: no backend answered this %s call: %s%s"
        log.warning(text, request_id, credential_set, settled.method, failed or "none", why)
    elif failed:
        text = "request %s, credential set %s: %s answered this %s call after %s"
        log.info(text, request_id, credential_set, settled.selected, settled.method, failed)


def _label(error: str) -> str:
    """An HTTP status, an error class or a code as it is; anything else, such as text or a token, as ``unknown``."""
    try:
        return identifier(error, "error") or "unknown"
    except ValueError:
        return "unknown"


def _unsent(
    done: Dispatched, holds: AttemptHolds, sent: Sent, error: WebRouterError, cause: Exception, stored: bool
) -> tuple[Dispatched, int]:
    """A call no backend was sent, its holds settled (``stored``), and its claim's status: its refusal, billed.

    Raises:
        NotSent: no decision was asked, so nothing reached a backend or a decider; the claim is freed.
        ExecutionError: ``SETTLEMENT_UNAVAILABLE`` for a billed decision not stored, as on a call that ran.
    """
    if not decided(holds):
        raise NotSent from cause
    if not stored:
        raise ExecutionError(ExecutionCode.SETTLEMENT_UNAVAILABLE) from error
    error.add_note(DECISION_BILLED)  # billed: the claim completes, so a retry with its key is not billed again
    sent.refused = error
    return done, HTTP_BAD_REQUEST


def unsent(results: list[AttemptResult]) -> bool:
    """Whether the call made attempts and each was refused before reaching its backend."""
    return bool(results) and all(result.error in UNSENT for result in results)


def _settled(call: Call, response: Any, results: list[AttemptResult], holds: AttemptHolds, started: float) -> Settled:
    total_ms = int((time.monotonic() - started) * MS_PER_SECOND)
    selected = None if response is None else response.provider
    decision_id = getattr(getattr(response, "decision", None), "decision_id", None)
    return Settled(call.method, selected, tuple(results), holds.hold.micros, total_ms, decision_id)


async def _settle_anyway(
    engine: Engine, principal: Principal, request_id: str, settled: Settled, holds: AttemptHolds
) -> None:
    """Charge what a call that raised sent; a failure here leaves its holds to orphan recovery."""
    try:
        await asyncio.shield(asyncio.to_thread(settle_call, engine, principal, request_id, settled, holds))
    except ExecutionError:
        log.warning("could not settle a call that raised", exc_info=True)


async def outliving_cancels(work: Awaitable[Any]) -> Any:
    """``work``'s result, however many cancels land meanwhile: a call charged by then keeps its answer at a stop."""
    running = asyncio.ensure_future(work)
    while not running.done():
        try:
            await asyncio.shield(running)
        except asyncio.CancelledError:
            cast(asyncio.Task[Any], asyncio.current_task()).uncancel()
    return running.result()
