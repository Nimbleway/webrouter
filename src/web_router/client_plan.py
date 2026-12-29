"""``plan()`` and ``run()`` on the routers: prompt-level routing, kept apart so ``client.py`` stops growing.

Experimental. :meth:`plan` works out, without running anything, which method
a prompt calls, with which options and backends: it finds the ``http(s)``
URLs in the prompt and holds them to ``url_policy``, builds every method's
candidates, asks the attached router, and merges its answer by the merge rule.
:meth:`run` calls the planned method on ``auto`` in the planned order, and
returns that method's own response with the plan's decision record on it,
and what the call tried: its attempts, its hops and the position that ran.
With no router the plan is ``search``, unless ``tool`` pins another method,
in the static order, or by the call's ``optimize_for``.

A prompt is sent as each method's main input: search, answer and research
take it as ``query``, browse as ``task`` and starts on its first URL, and
extract reads its URLs. With none, extract has no candidates -- unless a
router is attached, which may supply URLs in its ``params``: then extract is
offered, priced at one page, and the merge rule searches instead when the
router picks it without URLs.
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection
from contextlib import ExitStack
from time import monotonic

from web_router.client_plan_jobs import AsyncPlanJobs
from web_router.client_planner import _Planner
from web_router.hooks import acheck_response, check_response
from web_router.hooks_attempts import acheck_prompt, check_prompt, policed
from web_router.providers._deadline import call_deadline
from web_router.routing.contract import Budget, OptimizeFor, ToolName
from web_router.routing.goal import checked_goal, goal_option
from web_router.routing.metered import metered
from web_router.routing.plan_type import Plan
from web_router.routing.routed import SyncRouted
from web_router.types import (
    BrowseResponse,
    ExtractResponse,
    ResearchResponse,
    SearchResponse,
)
from web_router.types_answer import AnswerResponse

RunResponse = SearchResponse | ExtractResponse | AnswerResponse | ResearchResponse | BrowseResponse
"""What :meth:`~web_router.WebRouter.run` returns: the planned method's own response."""


class SyncPlan(_Planner, SyncRouted):
    def plan(
        self,
        prompt: str,
        *,
        budget: Budget | None = None,
        tool: ToolName | None = None,
        allowed_tools: Collection[str] | None = None,
        optimize_for: OptimizeFor | None = None,
    ) -> Plan:
        """Work out, without running it, the method, options and backends ``prompt`` would run with (experimental).

        Args:
            prompt: What the caller asks, in words. The router chooses the method; a URL can lead to billed
                research. Set ``tool="extract"`` to require extraction.
            budget: Caps the plan's candidates and maps research's effort, as on any routed call.
            tool: Pins the method; the router then orders its backends only.
            optimize_for: What to put first: ``cost``, ``speed``, ``quality``, or ``balanced`` for the default order.
                It wins over the router's own goal, and with no router attached it orders the plan's backends.
            allowed_tools: Offers the router only these methods. When none of them fits, the plan can still
                fall back to search, so check ``plan.tool`` before running it.

        Raises:
            MissingParameterError: for extract -- pinned with ``tool="extract"``, or the only method offered -- when
                the prompt names no URL to fetch, or ``url_policy`` refused every one it names, and no router
                supplied one: a plan ``run`` could not execute.
            ValueError: for a ``tool`` pinned outside ``allowed_tools``.
            InvalidParameterError: for an unknown ``optimize_for``.
        """
        goal = checked_goal(optimize_for)  # before the URL policy may look a host up
        with self._priced(), policed(self._hooks, "plan", {"prompt": prompt}) as checked:  # each candidate too
            parts = self._plan_request(prompt, budget, tool, self._screen(prompt), allowed_tools, goal)
            if parts.router is None:
                return self._planned(parts, None)
            if parts.router is self._router:  # before the attached router reads it; a goal's own ranks locally
                check_prompt(self._hooks, checked, parts.req.candidates, prompt)
            return self._planned(parts, parts.router.call(parts.req))

    def run(
        self,
        plan: Plan | str,
        *,
        budget: Budget | None = None,
        tool: ToolName | None = None,
        optimize_for: OptimizeFor | None = None,
    ) -> RunResponse:
        """Run ``plan``, or plan ``plan`` the prompt and run it, returning the method's own response (experimental).

        The response's ``decision`` is the plan's record, with what the budget spent. ``budget`` holds the
        run; for a prompt it holds the planning too. ``tool`` pins the method of a prompt's plan,
        and ``optimize_for`` orders it; neither changes a plan already made.
        """
        goal, started = checked_goal(optimize_for), monotonic()
        with self._priced() as snapshot, self._spending(lambda: getattr(plan, "tool", tool)), ExitStack() as stack:
            if isinstance(plan, str):
                stack.enter_context(call_deadline(None if budget is None else budget.time_limit_s))
                plan = self.plan(plan, budget=budget, tool=tool, **goal_option(goal))
            checked = stack.enter_context(policed(self._hooks, plan.tool, dict(plan.params)))
            chain, request, scope = self._run_scope(stack, plan, budget)
            answered = scope.settle(self._settled(getattr(chain, plan.tool)(request), plan))
        with self._priced(snapshot=snapshot):  # the snapshot the run started with
            answered = self._spent(metered(answered, plan.tool, request, started), plan.tool)
        return check_response(self._hooks, checked, answered)  # type: ignore[no-any-return]


class AsyncPlan(_Planner, AsyncPlanJobs):
    async def plan(
        self,
        prompt: str,
        *,
        budget: Budget | None = None,
        tool: ToolName | None = None,
        allowed_tools: Collection[str] | None = None,
        optimize_for: OptimizeFor | None = None,
    ) -> Plan:
        """As :meth:`SyncPlan.plan`, asking the router without blocking the event loop."""
        goal = checked_goal(optimize_for)
        with self._priced(), policed(self._hooks, "plan", {"prompt": prompt}) as checked:
            screened = await asyncio.to_thread(self._screen, prompt)
            parts = self._plan_request(prompt, budget, tool, screened, allowed_tools, goal)
            if parts.router is None:
                return self._planned(parts, None)
            if parts.router is self._router:
                await acheck_prompt(self._hooks, checked, parts.req.candidates, prompt)
            return self._planned(parts, await parts.router.acall(parts.req))

    async def run(
        self,
        plan: Plan | str,
        *,
        budget: Budget | None = None,
        tool: ToolName | None = None,
        optimize_for: OptimizeFor | None = None,
    ) -> RunResponse:
        """As :meth:`SyncPlan.run`."""
        goal, started = checked_goal(optimize_for), monotonic()
        with self._priced() as snapshot, self._spending(lambda: getattr(plan, "tool", tool)), ExitStack() as stack:
            if isinstance(plan, str):
                stack.enter_context(call_deadline(None if budget is None else budget.time_limit_s))
                plan = await self.plan(plan, budget=budget, tool=tool, **goal_option(goal))
            checked = stack.enter_context(policed(self._hooks, plan.tool, dict(plan.params)))
            chain, request, scope = self._run_scope(stack, plan, budget)
            answered = scope.settle(self._settled(await getattr(chain, f"a{plan.tool}")(request), plan))
        with self._priced(snapshot=snapshot):  # the snapshot the run started with
            answered = self._spent(metered(answered, plan.tool, request, started), plan.tool)
        return await acheck_response(self._hooks, checked, answered)


__all__ = ["AsyncPlan", "RunResponse", "SyncPlan"]
