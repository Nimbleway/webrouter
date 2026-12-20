"""Send one held call through its leased router, then settle it before the caller hears of success.

The key's ``admit`` hook is already in force around this call, so every attempt the library makes, a fallback a
router appended included, is checked against the grant immediately before it is sent. The call runs under the
hold's cost cap, and ``on_result`` collects what each attempt sent was charged. Settlement commits before this
returns, so an answer reaches the caller only once its bill is durable.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Engine

from web_router import AsyncWebRouter, WebRouterError
from web_router.routing import AttemptResult, attempt_hooks
from web_router_gateway.auth import Principal
from web_router_gateway.execution.constants import MS_PER_SECOND
from web_router_gateway.execution.errors import ExecutionError
from web_router_gateway.execution.hold import Hold
from web_router_gateway.execution.settlement import Settled, settle_call

HTTP_OK, HTTP_BAD_GATEWAY = 200, 502

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Call:
    """One paid call: a method, its parameters as the library's method takes them, and the backend asked for."""

    method: str
    params: dict[str, Any]
    provider: str


@dataclass(frozen=True)
class Dispatched:
    """A call that ran and was settled: its response (``None`` when every backend failed) and its bill."""

    response: Any
    settled: Settled


class Sent:
    """Set once a call is handed to its router: a call never handed over gives its hold back."""

    started = False


async def dispatch(
    engine: Engine, principal: Principal, router: AsyncWebRouter, call: Call, hold: Hold, sent: Sent, request_id: str
) -> tuple[Dispatched, int]:
    """Run ``call`` and settle it; returns the result and the status ``paid_call`` records for its claim."""
    sent.started = True
    results: list[AttemptResult] = []
    started = time.monotonic()
    response = None
    with attempt_hooks(on_result=results.append):
        try:
            response = await getattr(router, call.method)(**call.params, provider=call.provider, budget=hold.cap)
        except WebRouterError:
            response = None  # failed, timed out or stopped by its cap: settled below, answered with 502
        except BaseException:
            await _settle_anyway(engine, principal, request_id, _settled(call, None, results, hold, started))
            raise
    settled = _settled(call, response, results, hold, started)
    await asyncio.to_thread(settle_call, engine, principal, request_id, settled)
    return Dispatched(response, settled), HTTP_OK if response is not None else HTTP_BAD_GATEWAY


def _settled(call: Call, response: Any, results: list[AttemptResult], hold: Hold, started: float) -> Settled:
    total_ms = int((time.monotonic() - started) * MS_PER_SECOND)
    selected = None if response is None else response.provider
    decision_id = getattr(getattr(response, "decision", None), "decision_id", None)
    return Settled(call.method, selected, tuple(results), hold.micros, total_ms, decision_id)


async def _settle_anyway(engine: Engine, principal: Principal, request_id: str, settled: Settled) -> None:
    """Charge what a call that raised sent; a failure here leaves the hold to orphan recovery."""
    try:
        await asyncio.shield(asyncio.to_thread(settle_call, engine, principal, request_id, settled))
    except ExecutionError:
        log.warning("could not settle a call that raised", exc_info=True)
