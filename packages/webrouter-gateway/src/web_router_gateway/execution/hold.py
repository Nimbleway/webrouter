"""Price a call under one snapshot and hold its first attempt before anything is sent.

Each attempt is held on its own (:class:`~web_router_gateway.budgets.PerAttemptHold`): the first before the
retry claim, so a refusal sends nothing, and each fallback just before it runs (:mod:`.attempt_holds`). The call
runs under the key's per-call cap, except a call that may reach an unpriced backend: a cost cap never runs an
unpriced backend, so that call runs without one. Under ``deny`` an unpriced backend is passed over, and a call
with no priced backend left is refused.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from typing import cast

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from web_router import AsyncWebRouter
from web_router.constants import PROVIDER_AUTO
from web_router.constants_candidates import AUTO_GETTERS
from web_router.exceptions import ConfigurationError
from web_router.routing import Attempt, CostEstimate
from web_router.routing.contract import Budget, Candidate, ToolName
from web_router.routing.estimate import estimated
from web_router.routing.price_snapshot import snapshot_in_force
from web_router.routing.pricing import attempt_cost
from web_router.routing.router_setup import TOOL_OF
from web_router.types import NormalizedRequest, provider_name
from web_router.types_live_data import LiveDataRequest
from web_router_gateway.auth import Principal
from web_router_gateway.budgets import Admission, Outcome, PerAttemptHold, estimate_micros, grow, refusal, reserve
from web_router_gateway.budgets.money import MICROS_PER_DOLLAR
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.execution.constants import (
    HOLD_SECONDS,
    LIVE_DATA,
    MIN_HOLD_MICROS,
    UNPRICED_DENY,
    UNPRICED_FLAT,
)
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.grants import Grant, backend
from web_router_gateway.execution.windows import windows_for

REFUSED = {402: ExecutionCode.BUDGET_EXCEEDED, 429: ExecutionCode.BUDGET_TEMPORARILY_RESERVED}


@dataclass(frozen=True)
class Hold:
    """A call's first hold, the cost cap it runs under, and each candidate's price for the holds after it."""

    micros: int
    cap: Budget | None
    prices: dict[str, int] = field(default_factory=dict)
    cap_micros: int | None = None
    flat_micros: int = 0
    """What an attempt to an unpriced backend is billed when its answer states no cost: the flat policy's price."""
    denied: frozenset[str] = frozenset()
    """Candidates with no known price that ``deny`` passes over."""
    deny: bool = False
    """Whether the policy is ``deny``, so an attempt with no known price as sent is passed over too."""

    def price(self, candidate_id: str) -> int:
        """``candidate_id``'s price, an unpriced one as the policy prices it; an unknown one, the dearest."""
        return self.prices.get(candidate_id, max(self.prices.values(), default=0))

    def sent_price(self, attempt: Attempt) -> int | None:
        """``attempt``'s price as it will be sent, never below its listed one; ``None`` when the policy denies it.

        A router may set a priced option, such as ``search_depth``, after the estimate listed the chain, so the
        request ``attempt`` carries is priced again, under the snapshot in force: the call's own.
        """
        listed, cost = self.price(attempt.id), attempt_cost(attempt)
        if cost is None:
            return None if self.deny else max(listed, self.flat_micros)
        return max(listed, estimate_micros(Decimal(str(cost))))

    def over_cap(self, micros: int, spent: int = 0) -> bool:
        """Whether an attempt priced ``micros`` passes the per-call cap after ``spent``."""
        return self.cap_micros is not None and spent + micros > self.cap_micros

    def skips(self, candidate_id: str, spent: int = 0) -> bool:
        """Whether ``candidate_id`` must not be sent: denied as unpriced, or past the per-call cap after ``spent``."""
        return candidate_id in self.denied or self.over_cap(self.price(candidate_id), spent)

    def held(self, micros: int) -> int:
        """What to hold before an attempt priced ``micros`` runs: its price under the cap."""
        return max(MIN_HOLD_MICROS, PerAttemptHold().hold_for([micros], [self.cap_micros]))

    def attempt_micros(self, candidate_id: str) -> int:
        """What to hold before ``candidate_id`` runs at its listed price."""
        return self.held(self.price(candidate_id))


def chain_micros(estimate: CostEstimate, unpriced: str) -> dict[str, int]:
    """Each candidate's estimate in micro-dollars, an unpriced one priced as the policy says, or left out by deny."""
    found = {}
    for candidate in estimate.candidates:
        if candidate.est_cost_usd is not None:
            found[candidate.id] = estimate_micros(Decimal(str(candidate.est_cost_usd)))
        elif unpriced != UNPRICED_DENY:
            found[candidate.id] = flat_price(unpriced)
    return found


def flat_price(unpriced: str) -> int:
    """The flat price ``unpriced`` gives a backend with no known price; ``0`` when it runs unmetered."""
    if not unpriced.startswith(UNPRICED_FLAT):
        return 0
    return estimate_micros(Decimal(unpriced.removeprefix(UNPRICED_FLAT)))


def estimate_call(router: AsyncWebRouter, request: NormalizedRequest, provider: str) -> CostEstimate:
    """``request``'s estimate on ``router``, sent to ``provider``.

    A live data run has no chain: it is its one named backend at the snapshot's list price.

    Raises:
        UnsupportedParameterError: the backend named does not take an option ``request`` sets; its price would not say.
    """
    if isinstance(request, LiveDataRequest):
        return live_data_estimate(router, provider)
    if provider_name(provider) != PROVIDER_AUTO:
        getattr(router, AUTO_GETTERS[TOOL_OF[type(request)]])(provider).validate(request)
    return router.estimate(request, provider=provider)


def live_data_estimate(router: AsyncWebRouter, provider: str) -> CostEstimate:
    """The run's one candidate, priced as the snapshot in force lists ``live_data`` on its backend.

    Raises:
        ConfigurationError: the credential set holds no such live data backend.
    """
    name = router.get_live_data_provider(backend(provider)).name
    snapshot = snapshot_in_force()
    price = snapshot.listed(LIVE_DATA, name, None)
    candidate = Candidate(tool=cast(ToolName, LIVE_DATA), provider=name, est_cost_usd=price)
    return estimated(cast(ToolName, LIVE_DATA), [candidate], 0.0, snapshot.version)


def plan_hold(estimate: CostEstimate, grant: Grant, unpriced: str) -> Hold:
    """The first hold for a call whose candidates ``estimate`` lists.

    Raises:
        ConfigurationError: no backend in the credential set serves the call as asked, so nothing could run.
    """
    if not estimate.candidates:
        raise ConfigurationError("no backend in this credential set serves the call")
    prices = chain_micros(estimate, unpriced)
    if not prices:
        raise ExecutionError(ExecutionCode.UNPRICED_DENIED)
    cap_micros = grant.max_cost_micros
    if cap_micros is not None and min(prices.values()) > cap_micros:
        raise ExecutionError(ExecutionCode.COST_CAP_EXCEEDED)
    dollars = None if cap_micros is None else float(Decimal(cap_micros) / MICROS_PER_DOLLAR)
    cap = None if estimate.unpriced or dollars is None else Budget(max_cost_usd=dollars)
    denied = frozenset(candidate.id for candidate in estimate.candidates if candidate.id not in prices)
    first = Hold(0, cap, prices, cap_micros, flat_price(unpriced), denied, unpriced == UNPRICED_DENY)
    within = next(candidate.id for candidate in estimate.candidates if not first.skips(candidate.id))
    return replace(first, micros=first.attempt_micros(within))


def reserve_hold(
    engine: Engine, config: GatewayConfig, principal: Principal, reservation_id: str, micros: int, now: datetime
) -> None:
    """Hold ``micros`` as ``reservation_id`` in every window the call draws on, or refuse it; blocks on the store."""
    try:
        with engine.connect() as connection:
            window_ids = windows_for(connection, config, principal, now)
            expires_at = int(now.timestamp()) + HOLD_SECONDS
            admission = reserve(connection, reservation_id, window_ids, micros, expires_at=expires_at)
    except SQLAlchemyError as error:
        raise ExecutionError(ExecutionCode.BUDGET_STORE_UNAVAILABLE) from error
    if admission.outcome is Outcome.REPLAYED:
        raise ExecutionError(ExecutionCode.DUPLICATE_REQUEST_ID)
    _admitted(admission)


def grow_hold(engine: Engine, reservation_id: str, micros: int, now: datetime) -> None:
    """Raise the call's unused first hold to ``micros``, or refuse as :func:`reserve_hold` does; blocks on the store.

    A hold no longer held lapsed while the store missed its renewals, so it answers as the store being unavailable.
    """
    try:
        with engine.connect() as connection:
            admission = grow(connection, reservation_id, micros, expires_at=int(now.timestamp()) + HOLD_SECONDS)
    except (SQLAlchemyError, LookupError) as error:
        raise ExecutionError(ExecutionCode.BUDGET_STORE_UNAVAILABLE) from error
    _admitted(admission)


def _admitted(admission: Admission) -> None:
    refused = refusal(admission)
    if refused is not None:
        raise ExecutionError(REFUSED[refused.status], retry_after=admission.retry_after)
