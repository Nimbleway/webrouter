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
from dataclasses import dataclass
from time import monotonic

from web_router.client_estimate import Estimating
from web_router.client_plan_jobs import AsyncPlanJobs, PlanRun
from web_router.constants import PROVIDER_AUTO
from web_router.constants_candidates import ONE_PAGE_URL
from web_router.constants_routing import MSG_PLAN_PIN_NOT_ALLOWED
from web_router.constants_urls import MSG_PLAN_EXTRACT_NO_URL, MSG_PLAN_EXTRACT_REFUSED
from web_router.exceptions import MissingParameterError
from web_router.providers._deadline import call_deadline
from web_router.routing.candidates import CandidateSet, base_params, build_candidates, default_requests
from web_router.routing.contract import Budget, OptimizeFor, RouteRequest, ToolName
from web_router.routing.decide import decided
from web_router.routing.goal import checked_goal, goal_option, goal_router
from web_router.routing.invoke import AttachedRouter, RouterOutcome
from web_router.routing.metered import metered
from web_router.routing.plan_type import Plan
from web_router.routing.pool import limited
from web_router.routing.request_modes import runnable
from web_router.routing.routed import SyncRouted
from web_router.types import (
    BrowseResponse,
    ExtractRequest,
    ExtractResponse,
    ResearchResponse,
    SearchResponse,
)
from web_router.types_answer import AnswerResponse

RunResponse = SearchResponse | ExtractResponse | AnswerResponse | ResearchResponse | BrowseResponse
"""What :meth:`~web_router.WebRouter.run` returns: the planned method's own response."""


@dataclass(frozen=True)
class _PlanFor:
    """What a prompt is planned from: the router asked, if any, what it is shown, and the prompt's URLs."""

    router: AttachedRouter | None
    req: RouteRequest
    found: CandidateSet
    kept: list[str]
    refused: dict[str, str]


class _Planner(PlanRun, Estimating):
    """What both routers share for plan and run: the request a router is shown, the plan, the call it makes."""

    def _plan_request(
        self,
        prompt: str,
        budget: Budget | None,
        tool: ToolName | None,
        screen: tuple[list[str], dict[str, str]],
        allowed_tools: Collection[str] | None = None,
        goal: OptimizeFor | None = None,
    ) -> _PlanFor:
        """The router ``prompt``'s plan asks, what it is shown, the URLs kept, and those the URL policy refused."""
        if tool is not None and allowed_tools is not None and tool not in allowed_tools:
            raise ValueError(MSG_PLAN_PIN_NOT_ALLOWED.format(tool=tool, allowed=", ".join(sorted(allowed_tools))))
        router = self._router or goal_router(goal)
        budget = limited(budget, self)  # a shared budget in force caps the plan as it caps a call
        kept, refused = screen
        requests = default_requests(prompt, kept)
        if not kept and self._router is not None:
            # A router may supply the URLs itself; offered at one page, extract is chosen only if it does.
            requests["extract"] = ExtractRequest(urls=[ONE_PAGE_URL])
        if tool is not None:
            requests = {tool: requests[tool]} if tool in requests else {}
        if allowed_tools is not None:
            requests = {name: request for name, request in requests.items() if name in allowed_tools}
        modes = self._route_modes and router is self._router  # a goal's own router ranks backends alone
        found = build_candidates(self, requests, budget=budget, modes=modes, extra_modes=self._extra_modes)
        req = RouteRequest(
            prompt=prompt,
            candidates=found.candidates,
            deadline_s=0.0 if router is None else router.deadline(budget),
            urls=tuple(kept),
            budget=budget,
            pinned_tool=tool,
            optimize_for=goal,
        )
        return _PlanFor(router if runnable(req.candidates) else None, req, found, kept, refused)

    def _planned(self, parts: _PlanFor, outcome: RouterOutcome | None) -> Plan:
        req, kept, refused = parts.req, parts.kept, parts.refused
        asked = parts.router or self._router
        name = None if asked is None else asked.name
        out = decided(req, parts.found, outcome, router=name, url_check=self._router_url_check, refused=refused)
        params = {**base_params(out.tool, req.prompt, kept), **out.params}
        if out.tool == "extract" and not params["urls"]:
            # A pinned extract, or one with no search backend to move to: unpinned, the merge rule searches instead.
            refusals = "; ".join(f"{host}: {why}" for host, why in refused.items())
            detail = MSG_PLAN_EXTRACT_REFUSED.format(refused=refusals) if refused else MSG_PLAN_EXTRACT_NO_URL
            raise MissingParameterError(PROVIDER_AUTO, ["urls"], detail=detail)
        return Plan(
            prompt=req.prompt, tool=out.tool, params=params, providers={out.tool: out.providers}, decision=out.record
        )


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
        with self._priced():
            parts = self._plan_request(prompt, budget, tool, self._screen(prompt), allowed_tools, goal)
            outcome = None if parts.router is None else parts.router.call(parts.req)
            return self._planned(parts, outcome)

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
            chain, request, scope = self._run_scope(stack, plan, budget)
            answered = scope.settle(self._settled(getattr(chain, plan.tool)(request), plan))
        with self._priced(snapshot=snapshot):  # the snapshot the run started with
            return self._spent(metered(answered, plan.tool, request, started), plan.tool)  # type: ignore[no-any-return]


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
        with self._priced():
            parts = self._plan_request(
                prompt, budget, tool, await asyncio.to_thread(self._screen, prompt), allowed_tools, goal
            )
            outcome = None if parts.router is None else await parts.router.acall(parts.req)
            return self._planned(parts, outcome)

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
            chain, request, scope = self._run_scope(stack, plan, budget)
            answered = scope.settle(self._settled(await getattr(chain, f"a{plan.tool}")(request), plan))
        with self._priced(snapshot=snapshot):  # the snapshot the run started with
            return self._spent(metered(answered, plan.tool, request, started), plan.tool)  # type: ignore[no-any-return]


__all__ = ["AsyncPlan", "RunResponse", "SyncPlan"]
