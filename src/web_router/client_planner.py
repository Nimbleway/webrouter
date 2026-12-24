"""What ``plan()`` and ``run()`` share on both routers: what a router is shown, and the plan made of its answer.

Experimental. See :mod:`web_router.client_plan`.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

from web_router.client_estimate import Estimating
from web_router.client_plan_jobs import PlanRun
from web_router.constants import PROVIDER_AUTO
from web_router.constants_candidates import ONE_PAGE_URL
from web_router.constants_routing import MSG_PLAN_PIN_NOT_ALLOWED
from web_router.constants_urls import MSG_PLAN_EXTRACT_NO_URL, MSG_PLAN_EXTRACT_REFUSED
from web_router.exceptions import MissingParameterError
from web_router.routing.candidates import CandidateSet, base_params, build_candidates, default_requests
from web_router.routing.contract import Budget, OptimizeFor, RouteRequest, ToolName
from web_router.routing.decide import decided
from web_router.routing.goal import goal_router
from web_router.routing.invoke import AttachedRouter, RouterOutcome
from web_router.routing.plan_type import Plan
from web_router.routing.pool import limited
from web_router.routing.request_modes import runnable
from web_router.types import ExtractRequest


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
