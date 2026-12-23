"""``plan()`` and ``run()`` on the routers: prompt-level routing, kept apart so ``client.py`` stops growing.

Experimental. :meth:`plan` works out, without running anything, which method
a prompt calls, with which options and backends: it finds the ``http(s)``
URLs in the prompt and holds them to ``url_policy``, builds every method's
candidates, asks the attached router, and merges its answer by the merge rule.
:meth:`run` calls the planned method on ``auto`` in the planned order, and
returns that method's own response with the plan's decision record on it,
and what the call tried: its attempts, its hops and the position that ran.
With no router the plan is the static order: ``search``, unless ``tool``
pins another method.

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

from web_router.client_estimate import Estimating
from web_router.client_plan_jobs import AsyncPlanJobs, PlanRun
from web_router.constants import PROVIDER_AUTO
from web_router.constants_candidates import ONE_PAGE_URL
from web_router.constants_routing import MSG_PLAN_PIN_NOT_ALLOWED
from web_router.constants_urls import MSG_PLAN_EXTRACT_NO_URL, MSG_PLAN_EXTRACT_REFUSED
from web_router.exceptions import MissingParameterError
from web_router.hooks import acheck_prompt, acheck_response, check_prompt, check_response
from web_router.hooks_attempts import policed
from web_router.providers._deadline import call_deadline
from web_router.routing.candidates import CandidateSet, base_params, build_candidates, default_requests
from web_router.routing.contract import Budget, RouteRequest, ToolName
from web_router.routing.decide import decided
from web_router.routing.invoke import RouterOutcome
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


class _Planner(PlanRun, Estimating):
    """What both routers share for plan and run: the request a router is shown, the plan, the call it makes."""

    def _plan_request(
        self,
        prompt: str,
        budget: Budget | None,
        tool: ToolName | None,
        screen: tuple[list[str], dict[str, str]],
        allowed_tools: Collection[str] | None = None,
    ) -> tuple[RouteRequest, CandidateSet, list[str], dict[str, str]]:
        """The router's request for ``prompt``, its candidates, the URLs kept, and those the URL policy refused."""
        if tool is not None and allowed_tools is not None and tool not in allowed_tools:
            raise ValueError(MSG_PLAN_PIN_NOT_ALLOWED.format(tool=tool, allowed=", ".join(sorted(allowed_tools))))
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
        found = build_candidates(self, requests, budget=budget, modes=self._route_modes, extra_modes=self._extra_modes)
        req = RouteRequest(
            prompt=prompt,
            candidates=found.candidates,
            deadline_s=0.0 if self._router is None else self._router.deadline(budget),
            urls=tuple(kept),
            budget=budget,
            pinned_tool=tool,
        )
        return req, found, kept, refused

    def _planned(
        self, plan_for: tuple[RouteRequest, CandidateSet, list[str], dict[str, str]], outcome: RouterOutcome | None
    ) -> Plan:
        req, found, kept, refused = plan_for
        name = None if self._router is None else self._router.name
        out = decided(req, found, outcome, router=name, url_check=self._router_url_check, refused=refused)
        params = {**base_params(out.tool, req.prompt, kept), **out.params}
        if out.tool == "extract" and not params["urls"]:
            # A pinned extract, or one with no search backend to move to: unpinned, the merge rule searches instead.
            refusals = "; ".join(f"{host}: {why}" for host, why in refused.items())
            detail = MSG_PLAN_EXTRACT_REFUSED.format(refused=refusals) if refused else MSG_PLAN_EXTRACT_NO_URL
            raise MissingParameterError(PROVIDER_AUTO, ["urls"], detail=detail)
        return Plan(
            prompt=req.prompt, tool=out.tool, params=params, providers={out.tool: out.providers}, decision=out.record
        )

    def _asks(self, req: RouteRequest) -> bool:
        return self._router is not None and runnable(req.candidates)


class SyncPlan(_Planner, SyncRouted):
    def plan(
        self,
        prompt: str,
        *,
        budget: Budget | None = None,
        tool: ToolName | None = None,
        allowed_tools: Collection[str] | None = None,
    ) -> Plan:
        """Work out, without running it, the method, options and backends ``prompt`` would run with (experimental).

        Args:
            prompt: What the caller asks, in words. The router chooses the method; a URL can lead to billed
                research. Set ``tool="extract"`` to require extraction.
            budget: Caps the plan's candidates and maps research's effort, as on any routed call.
            tool: Pins the method; the router then orders its backends only.
            allowed_tools: Offers the router only these methods. When none of them fits, the plan can still
                fall back to search, so check ``plan.tool`` before running it.

        Raises:
            MissingParameterError: for extract -- pinned with ``tool="extract"``, or the only method offered -- when
                the prompt names no URL to fetch, or ``url_policy`` refused every one it names, and no router
                supplied one: a plan ``run`` could not execute.
            ValueError: for a ``tool`` pinned outside ``allowed_tools``.
        """
        with self._priced(), policed(self._hooks, "plan", {"prompt": prompt}) as checked:  # each candidate too
            parts = self._plan_request(prompt, budget, tool, self._screen(prompt), allowed_tools)
            if self._router is None or not self._asks(parts[0]):
                return self._planned(parts, None)
            check_prompt(self._hooks, checked, parts[0].candidates, prompt)  # before the router reads it
            return self._planned(parts, self._router.call(parts[0]))

    def run(self, plan: Plan | str, *, budget: Budget | None = None, tool: ToolName | None = None) -> RunResponse:
        """Run ``plan``, or plan ``plan`` the prompt and run it, returning the method's own response (experimental).

        The response's ``decision`` is the plan's record, with what the budget spent. ``budget`` holds the
        run; for a prompt it holds the planning too. ``tool`` pins the method of a prompt's plan.
        """
        started = monotonic()
        with self._priced() as snapshot, self._spending(lambda: getattr(plan, "tool", tool)), ExitStack() as stack:
            if isinstance(plan, str):
                stack.enter_context(call_deadline(None if budget is None else budget.time_limit_s))
                plan = self.plan(plan, budget=budget, tool=tool)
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
    ) -> Plan:
        """As :meth:`SyncPlan.plan`, asking the router without blocking the event loop."""
        with self._priced(), policed(self._hooks, "plan", {"prompt": prompt}) as checked:
            screened = await asyncio.to_thread(self._screen, prompt)
            parts = self._plan_request(prompt, budget, tool, screened, allowed_tools)
            if self._router is None or not self._asks(parts[0]):
                return self._planned(parts, None)
            await acheck_prompt(self._hooks, checked, parts[0].candidates, prompt)
            return self._planned(parts, await self._router.acall(parts[0]))

    async def run(self, plan: Plan | str, *, budget: Budget | None = None, tool: ToolName | None = None) -> RunResponse:
        """As :meth:`SyncPlan.run`."""
        started = monotonic()
        with self._priced() as snapshot, self._spending(lambda: getattr(plan, "tool", tool)), ExitStack() as stack:
            if isinstance(plan, str):
                stack.enter_context(call_deadline(None if budget is None else budget.time_limit_s))
                plan = await self.plan(plan, budget=budget, tool=tool)
            checked = stack.enter_context(policed(self._hooks, plan.tool, dict(plan.params)))
            chain, request, scope = self._run_scope(stack, plan, budget)
            answered = scope.settle(self._settled(await getattr(chain, f"a{plan.tool}")(request), plan))
        with self._priced(snapshot=snapshot):  # the snapshot the run started with
            answered = self._spent(metered(answered, plan.tool, request, started), plan.tool)
        return await acheck_response(self._hooks, checked, answered)


__all__ = ["AsyncPlan", "RunResponse", "SyncPlan"]
