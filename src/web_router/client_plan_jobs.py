"""Start a planned job and wait for its answer, using the same budget and route as run()."""

from __future__ import annotations

import asyncio
import logging
from contextlib import ExitStack
from functools import partial
from time import monotonic
from typing import Any

from web_router.constants import PROVIDER_AUTO
from web_router.constants_candidates import AUTO_GETTERS
from web_router.constants_policy import JOB_CHECK_WAIT, LOG_POLICY_ANSWER_UNCHECKED
from web_router.exceptions import BrowseTimeoutError, ResearchTimeoutError
from web_router.exceptions_budget import BudgetExceededError
from web_router.exceptions_policy import PolicyError
from web_router.hooks_attempts import policed
from web_router.hooks_jobs import gated
from web_router.providers._deadline import current_deadline
from web_router.providers.base import BrowseJob, ResearchJob
from web_router.routing.attempts import CallRoute, in_route
from web_router.routing.budget import budget_scope, recorded
from web_router.routing.candidates import REQUEST_OF
from web_router.routing.contract import Budget
from web_router.routing.decide import router_set
from web_router.routing.eligible import budget_dropped
from web_router.routing.plan_type import Plan
from web_router.routing.price_snapshot import snapshot_in_force
from web_router.routing.pricing import measured_costs_in_force
from web_router.routing.record import stamp
from web_router.routing.routed import AsyncRouted
from web_router.routing.router_setup import RouterSetup
from web_router.routing.submitted import answered_job, charged
from web_router.types import BrowseResponse, NormalizedRequest, ResearchResponse
from web_router.types_decision import DecisionRecord

_LOG = logging.getLogger(__name__)


class PlanRun(RouterSetup):
    """The shared route, budget scope, and decision record for running a plan."""

    def _run_scope(self, stack: ExitStack, plan: Plan, budget: Budget | None) -> tuple[Any, NormalizedRequest, Any]:
        """The ``auto`` the plan runs on, its request, and the budget's scope, entered with the plan's order."""
        chain = getattr(self, AUTO_GETTERS[plan.tool])(PROVIDER_AUTO)
        request = REQUEST_OF[plan.tool](**{k: v for k, v in plan.params.items() if v is not None})
        scope = stack.enter_context(
            recorded(stack.enter_context(budget_scope(budget, plan.tool, chain, request, self)))
        )
        _ordered(stack, plan)
        return chain, request, scope

    @staticmethod
    def _record(plan: Plan) -> DecisionRecord:
        """The plan's record; a plan made by hand, whose record has no id, is stamped here."""
        return plan.decision if plan.decision.decision_id else plan.decision.model_copy(update=stamp(plan.prompt))

    def _settled(self, response: Any, plan: Plan) -> Any:
        """``response`` with the plan's record."""
        return response.model_copy(update={"decision": self._record(plan)})


class AsyncPlanJobs(PlanRun, AsyncRouted):
    """Planned jobs that can hand back a handle while their backend keeps going."""

    async def submit_planned(
        self, plan: Plan, budget: Budget | None, wait: float
    ) -> tuple[ResearchJob | BrowseJob, ResearchResponse | BrowseResponse | None, float]:
        """Start ``plan``'s research or browse run and await its answer for ``wait`` seconds at most.

        Start under the plan's order and budget, then apply the shorter tool wait to the answer. A deadline
        around the start would make that short wait part of backend selection and rule out longer jobs.

        Return the job, its answer if ready, and the polling window allowed after startup. The reported cost then
        settles the estimate. A pending job's decision includes the start's charge, and its answer is metered and
        logged once when first seen. The policy hooks check the start as :meth:`run` does, and the answer before it
        is returned or a poll shows it. An answer they gave no decision on, failed on, or are still checking after
        ``JOB_CHECK_WAIT`` is not returned: the job is then ``completed``, and its next poll asks them again, or waits
        for the check still running.
        """
        started = monotonic()
        # The router's costs, as run() has them: its plan priced the start, so the start's admission must too.
        with self._priced(), self._spending(plan.tool), ExitStack() as stack:
            checked = stack.enter_context(policed(self._hooks, plan.tool, dict(plan.params)))
            chain, request, scope = self._run_scope(stack, plan, budget)
            job: ResearchJob | BrowseJob = await chain.asubmit(request)
            job.decision = charged(scope, self._record(plan), job.provider)
            costs = measured_costs_in_force()  # its start's pricing, not that of whichever call first polls it
            job.meter(
                partial(
                    answered_job,
                    job=job,
                    tool=plan.tool,
                    request=request,
                    started=started,
                    router=self,
                    costs=costs,
                    snapshot=snapshot_in_force(),
                    ledger=scope.ledger,
                )
            )
            deadline = current_deadline()
            waited = wait if deadline is None else min(wait, max(0.0, deadline.left()))
            try:
                answer = scope.settle(self._settled(await job.aresult(timeout=waited), plan))
            except (ResearchTimeoutError, BrowseTimeoutError):
                answer = None
        if answer is not None and checked is not None:
            job.decision = answer.decision  # what it settled at, for the hooks to see
        gated(job, self._hooks, checked)  # after the settlement: a refused answer was still billed
        if answer is not None and checked is not None:
            try:
                answer = await asyncio.wait_for(job.aresult(), JOB_CHECK_WAIT)  # the check goes on after it
            except PolicyError:
                raise
            except Exception as error:  # no decision (in time), or a hook's bug: the billed run's job must not be lost
                _LOG.warning(LOG_POLICY_ANSWER_UNCHECKED, type(error).__name__)  # not its text: it may quote the answer
                answer = None
        return job, answer, waited


def _ordered(stack: ExitStack, plan: Plan) -> None:
    """Put the plan's order for its method in force beside the budget's hook.

    A plan that names no order for its method, as one made by hand may, leaves ``auto``'s own. An empty order
    runs nothing: planning left the method no backend. When the budget left them out, that is
    :class:`~web_router.BudgetExceededError`, naming each, as a budgeted call raises when nothing fits;
    otherwise ``auto``, offered no member, raises as it does with none to try.

    Raises:
        BudgetExceededError: for an empty order whose record says the budget dropped the method's backends.
    """
    providers = plan.providers.get(plan.tool)
    if providers is None:
        return
    if not providers and (skipped := budget_dropped(plan)):
        raise BudgetExceededError(skipped)
    route = CallRoute(order={plan.tool: list(providers)}, router_params=router_set(plan.decision))
    stack.enter_context(in_route(route))
