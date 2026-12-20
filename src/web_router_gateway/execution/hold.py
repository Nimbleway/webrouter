"""Price a call under one snapshot and hold its worst case before anything is sent.

The hold covers every attempt the call could make, fallbacks included, at the prices of the snapshot the call
then runs under, capped by the key's per-call limit. A backend with no known price is refused (``deny``),
counted as free (``unmetered``) or held at a flat price (``flat:<usd>``), as the policy says. The call runs with
a cost cap equal to its hold, so an attempt that would overrun it is never sent; a call that may reach an
unpriced backend runs without one, since a cost cap never runs an unpriced backend.

A budget store that cannot be reached refuses the call with 503 before any provider is called. With no spool to
record spend elsewhere, ``on_store_error: allow_unbudgeted`` refuses it too.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from web_router.routing import CostEstimate
from web_router.routing.contract import Budget
from web_router_gateway.auth import Principal
from web_router_gateway.budgets import HoldStrategy, Outcome, WholeChainHold, estimate_micros, refusal, reserve
from web_router_gateway.budgets.money import MICROS_PER_DOLLAR
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.execution.constants import HOLD_SECONDS, MIN_HOLD_MICROS, UNPRICED_DENY, UNPRICED_FLAT
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.grants import Grant
from web_router_gateway.execution.windows import windows_for

REFUSED = {402: ExecutionCode.BUDGET_EXCEEDED, 429: ExecutionCode.BUDGET_TEMPORARILY_RESERVED}


@dataclass(frozen=True)
class Hold:
    """What a call holds, and the cost cap it runs under (``None`` when it may reach an unpriced backend)."""

    micros: int
    cap: Budget | None


def chain_micros(estimate: CostEstimate, unpriced: str) -> list[int]:
    """Each candidate's estimate in micro-dollars, an unpriced one priced as the policy says."""
    found = []
    for candidate in estimate.candidates:
        if candidate.est_cost_usd is not None:
            found.append(estimate_micros(Decimal(str(candidate.est_cost_usd))))
        elif unpriced == UNPRICED_DENY:
            raise ExecutionError(ExecutionCode.UNPRICED_DENIED)
        elif unpriced.startswith(UNPRICED_FLAT):
            found.append(estimate_micros(Decimal(unpriced.removeprefix(UNPRICED_FLAT))))
        else:
            found.append(0)  # unmetered
    return found


def plan_hold(estimate: CostEstimate, grant: Grant, unpriced: str, strategy: HoldStrategy | None = None) -> Hold:
    """The hold for a call whose candidates ``estimate`` lists; a call with none is refused as unservable."""
    if not estimate.candidates:
        raise ExecutionError(ExecutionCode.PROVIDER_ERROR)
    chain = chain_micros(estimate, unpriced)
    if grant.max_cost_micros is not None and min(chain) > grant.max_cost_micros:
        raise ExecutionError(ExecutionCode.COST_CAP_EXCEEDED)
    held = (strategy or WholeChainHold()).hold_for(chain, [grant.max_cost_micros])
    micros = max(MIN_HOLD_MICROS, held)
    cap = None if estimate.unpriced else Budget(max_cost_usd=float(Decimal(micros) / MICROS_PER_DOLLAR))
    return Hold(micros, cap)


def reserve_hold(
    engine: Engine, config: GatewayConfig, principal: Principal, request_id: str, micros: int, now: datetime
) -> None:
    """Hold ``micros`` for ``request_id`` in every window the call draws on, or refuse it; runs in a thread."""
    try:
        with engine.connect() as connection:
            window_ids = windows_for(connection, config, principal, now)
            expires_at = int(now.timestamp()) + HOLD_SECONDS
            admission = reserve(connection, request_id, window_ids, micros, expires_at=expires_at)
    except SQLAlchemyError as error:
        raise ExecutionError(ExecutionCode.BUDGET_STORE_UNAVAILABLE) from error
    if admission.outcome is Outcome.REPLAYED:
        raise ExecutionError(ExecutionCode.DUPLICATE_REQUEST_ID)
    refused = refusal(admission)
    if refused is not None:
        raise ExecutionError(REFUSED[refused.status], retry_after=admission.retry_after)
