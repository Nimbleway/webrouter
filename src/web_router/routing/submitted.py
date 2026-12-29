"""A job's start held to a shared budget: ``submit_research`` and ``submit_browse`` as the routers run them.

A job's start is what bills, so inside ``wr.budget(...)`` it is
reserved like any other attempt, and research with no effort set runs at the
one the budget maps, as :mod:`web_router.routing.routed` maps it for
``research()``.
"""

from __future__ import annotations

from functools import partial
from time import monotonic
from types import MappingProxyType
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

from web_router.providers._cooldown import noting
from web_router.providers._runtime import lent
from web_router.providers.base import Job
from web_router.routing.attempts import in_route
from web_router.routing.budget import BudgetedCall, budget_scope
from web_router.routing.contract import ToolName
from web_router.routing.cost_order import budget_route
from web_router.routing.effort_call import unrouted
from web_router.routing.ledger import Ledger
from web_router.routing.metered import metered
from web_router.routing.pool import limited
from web_router.routing.price_snapshot import PriceSnapshot, pinned_snapshot, snapshot_in_force
from web_router.routing.pricing import MeasuredCosts, measured_costs
from web_router.routing.settlement import settle_reported
from web_router.spend_record import log_spent
from web_router.types import NormalizedRequest
from web_router.types_decision import DecisionRecord

_ResponseT = TypeVar("_ResponseT", bound=BaseModel)
_JobT = TypeVar("_JobT", bound="Job[Any, Any, Any]", covariant=True)
_UNROUTED: MeasuredCosts = MappingProxyType({})
"""No router routes a job's start, so no router's measured costs price it: only the price list does."""


class _Submits(Protocol[_JobT]):
    def submit(self, request: Any) -> _JobT: ...


class _ASubmits(Protocol[_JobT]):
    async def asubmit(self, request: Any) -> _JobT: ...


def submitted(tool: ToolName, backend: _Submits[_JobT], request: NormalizedRequest, router: object) -> _JobT:
    """``backend``'s job for ``request``, its start held to ``router``'s shared budget in force, if any (:mod:`.pool`).

    A job's start is what bills, so inside ``wr.budget(...)`` each attempt to
    start one is reserved like any other, and research with no effort set runs
    at the one the budget maps, as ``research()`` does; with no shared budget
    it starts as it would without one. A named backend's 429 or 402 starts its
    cooldown on ``router``, as a routed call's does. No router routes a job,
    so its effort, its start and its answer are priced from the price list
    alone, never at a router's measured costs, its own or an enclosing
    router's, wherever the job is polled. The job's ``decision``
    carries the effort and, under a budget, what it charged the start, as
    ``research()``'s does. Its answer is metered and written to the router's
    spend log once, when it is first seen, as a call's is.
    """
    started, snapshot = monotonic(), snapshot_in_force()  # as the start's ledger reads it, before any hook runs
    runtime = getattr(router, "_runtime", None)
    with measured_costs(_UNROUTED):  # the effort, the start's admission and its answer, priced from the list alone
        # Before the scope, which admits a named backend.
        budget = limited(None, router)
        request, record = unrouted(backend, request, budget)
        route, record = budget_route(backend, tool, request, budget, record)
        with (
            lent(runtime),
            budget_scope(None, tool, backend, request, router) as scope,
            noting(runtime, backend),
            in_route(route),
        ):
            job = backend.submit(request)
            job.decision = charged(scope, record, job.provider)
    meter = partial(
        answered_job,
        job=job,
        tool=tool,
        request=request,
        started=started,
        router=router,
        costs=_UNROUTED,
        snapshot=snapshot,
        ledger=scope.ledger,
    )
    job.meter(meter)
    return job


async def asubmitted(tool: ToolName, backend: _ASubmits[_JobT], request: NormalizedRequest, router: object) -> _JobT:
    """As :func:`submitted`, awaited."""
    started, snapshot = monotonic(), snapshot_in_force()  # as the start's ledger reads it, before any hook runs
    runtime = getattr(router, "_runtime", None)
    with measured_costs(_UNROUTED):  # the effort, the start's admission and its answer, priced from the list alone
        # Before the scope, which admits a named backend.
        budget = limited(None, router)
        request, record = unrouted(backend, request, budget)
        route, record = budget_route(backend, tool, request, budget, record)
        with (
            lent(runtime),
            budget_scope(None, tool, backend, request, router) as scope,
            noting(runtime, backend),
            in_route(route),
        ):
            job = await backend.asubmit(request)
            job.decision = charged(scope, record, job.provider)
    meter = partial(
        answered_job,
        job=job,
        tool=tool,
        request=request,
        started=started,
        router=router,
        costs=_UNROUTED,
        snapshot=snapshot,
        ledger=scope.ledger,
    )
    job.meter(meter)
    return job


def answered_job(
    response: _ResponseT,
    *,
    job: Job[Any, Any, Any],
    tool: ToolName,
    request: NormalizedRequest,
    started: float,
    router: object,
    costs: MeasuredCosts,
    ledger: Ledger | None = None,
    snapshot: PriceSnapshot | None = None,
) -> _ResponseT:
    """``response`` with what the run took and cost, written to ``router``'s spend log when it keeps one.

    It is priced at ``costs`` and ``snapshot``, the measured costs and prices in force when the job started, not
    at those of whichever call first polls it (with no snapshot passed, those in force now). The entry carries
    the job's ``decision``, which the job puts on the answer only after this runs.
    """
    with measured_costs(costs), pinned_snapshot(snapshot or snapshot_in_force()):
        answered = metered(response, tool, request, started)
    logged = answered if job.decision is None else answered.model_copy(update={"decision": job.decision})
    if ledger is not None and ledger.closed:  # the start already charged its estimate to the pool
        settle_reported(ledger, answered, empty=False)
    log_spent(getattr(router, "_spend_sink", None), logged, tool)
    return answered


def charged(scope: BudgetedCall[Any], record: DecisionRecord | None, provider: str) -> DecisionRecord | None:
    """``record`` with what ``scope``'s budget charged the start ``provider`` made; as it is with no budget."""
    return record if scope.ledger is None or scope.bare else scope.ledger.record(record, answered=provider)
