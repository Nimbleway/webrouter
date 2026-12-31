"""The ``web_run`` tool and the routing tools' table: plan a prompt with the operator's router, and run it.

Experimental. The router and the ceiling come from
:class:`~web_router.mcp.routing_config.McpRouting`, read once at startup; the
budget tools are :mod:`web_router.mcp.budget`'s.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Collection, Mapping
from typing import TYPE_CHECKING, Any

from web_router._urls import urls_in
from web_router.constants import (
    MCP_MSG_BROWSE_PENDING,
    MCP_MSG_RESEARCH_PENDING,
    MCP_TOOL_ANSWER,
    MCP_TOOL_BROWSE,
    MCP_TOOL_EXTRACT,
    MCP_TOOL_RESEARCH,
    MCP_TOOL_SEARCH,
)
from web_router.constants_budget import SKIP_PRICE_DENIED, SKIP_PRICE_UNKNOWN, SKIP_ROUTE_REFUSED
from web_router.constants_candidates import MSG_DROPPED_DENIED, MSG_DROPPED_UNKNOWN_COST
from web_router.constants_mcp import (
    MCP_ROUTER_OPERATOR,
    MCP_TOOL_BUDGET_START,
    MCP_TOOL_BUDGET_STATUS,
    MCP_TOOL_WEB_RUN,
)
from web_router.constants_mcp_context import (
    ENV_MCP_TOOLS,
    MCP_MSG_NOTHING_FITS,
    MCP_MSG_PLAN_NOT_SERVED,
    MCP_MSG_PRICE_UNKNOWN,
    MCP_MSG_READ_OVER_BUDGET,
)
from web_router.constants_mcp_env import MCP_DECISION_BRIEF_FIELDS
from web_router.exceptions_budget import BudgetExceededError
from web_router.mcp.budget import budget_start, budget_status, positive_limit
from web_router.mcp.hooks import check_plan
from web_router.mcp.identity import usable
from web_router.mcp.page_read import shape_read
from web_router.mcp.shaping import redact, result_budget, shape_browse, shape_pending, shape_research, shape_search
from web_router.mcp.shaping_answer import shape_answer
from web_router.mcp.shaping_extract import shape_extract
from web_router.providers._deadline import call_deadline, current_deadline
from web_router.routing.contract import Budget, candidate_id
from web_router.routing.eligible import budget_dropped
from web_router.routing.goal import goal_option
from web_router.routing.merge_shape import TOOLS
from web_router.routing.plan_type import Plan
from web_router.routing.url_policy import public_only
from web_router.types import (
    BrowseResponse,
    ExtractResponse,
    ResearchResponse,
    SearchResponse,
)
from web_router.types_answer import AnswerResponse
from web_router.types_decision import DecisionRecord

if TYPE_CHECKING:
    from web_router.client_plan import RunResponse
    from web_router.mcp.tools import WebRouterTools

_SHAPERS: dict[type, tuple[str, Callable[..., dict[str, Any]]]] = {
    SearchResponse: (MCP_TOOL_SEARCH, shape_search),
    ExtractResponse: (MCP_TOOL_EXTRACT, shape_extract),
    AnswerResponse: (MCP_TOOL_ANSWER, shape_answer),
    ResearchResponse: (MCP_TOOL_RESEARCH, shape_research),
    BrowseResponse: (MCP_TOOL_BROWSE, shape_browse),
}
"""Each response ``run`` can return: the method it is from, and how that method's own tool shapes it."""

_CAPS = ("max_cost_usd", "time_limit_s")
"""``web_run``'s own caps on one call, each held to the same rule as ``budget_start``'s limits."""

_JOBS: dict[str, str] = {MCP_TOOL_RESEARCH: MCP_MSG_RESEARCH_PENDING, MCP_TOOL_BROWSE: MCP_MSG_BROWSE_PENDING}
"""The methods that run as jobs, and the note a handle to one carries: ``web_run`` waits for them as their own
tools do, then hands back a handle."""


_UNPRICED = (SKIP_PRICE_UNKNOWN, SKIP_PRICE_DENIED, MSG_DROPPED_DENIED, MSG_DROPPED_UNKNOWN_COST.partition("{")[0])
"""How each reason to leave a backend out for its unknown price starts, at planning and at the call."""


def _shown(tools: WebRouterTools, record: DecisionRecord | None, *, full: bool = False) -> dict[str, Any] | None:
    """``record`` as the client gets it: an operator's router named ``operator``, as capabilities name it.

    A run's result carries only :data:`MCP_DECISION_BRIEF_FIELDS` unless the operator set ``WEB_ROUTER_MCP_DECISION``
    to ``full``; a ``dry_run`` plan, asked for to see the routing, carries all of it.
    """
    if record is None:
        return None
    full = full or tools.routing.full_decision
    shown = record.model_dump(exclude_none=True, include=None if full else set(MCP_DECISION_BRIEF_FIELDS))
    if tools.routing.router_name == MCP_ROUTER_OPERATOR and "router" in shown:
        shown["router"] = MCP_ROUTER_OPERATOR  # its class or function name is the operator's code, not the client's
    return shown


def _plan_payload(tools: WebRouterTools, plan: Plan) -> dict[str, Any]:
    vendors = {tool: list(order) for tool, order in plan.providers.items()}
    return {
        "tool": plan.tool,
        "params": dict(plan.params),
        "providers": vendors,
        "vendors": vendors,
        "decision": _shown(tools, plan.decision, full=True),
    }


def _refusal(reasons: Collection[str], over_budget: str = MCP_MSG_NOTHING_FITS) -> str:
    """``over_budget``, unless ``reasons`` are all a price nobody knows, which no larger budget helps."""
    return MCP_MSG_PRICE_UNKNOWN if reasons and all(why.startswith(_UNPRICED) for why in reasons) else over_budget


def _unread(plan: Plan) -> dict[str, str]:
    """The readers the budget left out, each with why, when the router's first choice was to read a page the prompt
    names and none is left; empty otherwise, as for an extract set aside for having no URL it may read."""
    first = next((name for name in plan.decision.ignored or () if name in TOOLS), None)
    readers = candidate_id(MCP_TOOL_EXTRACT, "")
    left = any(cid.startswith(readers) for cid in plan.decision.offered or ())
    if first != MCP_TOOL_EXTRACT or left:
        return {}
    readable = any(public_only(url) is None for url in urls_in(plan.prompt))
    return budget_dropped(plan, MCP_TOOL_EXTRACT) if readable else {}


def _blocked(plan: Plan, served: Collection[str]) -> str | None:
    """Why ``plan`` is shown and never run, or ``None`` when it runs."""
    deadline = current_deadline()
    if deadline is not None and deadline.left() <= 0:  # the planning used it up
        return MCP_MSG_NOTHING_FITS
    if unread := _unread(plan):
        return _refusal(unread.values(), MCP_MSG_READ_OVER_BUDGET)
    if not plan.providers.get(plan.tool):
        methods = [plan.tool] if plan.decision.offered else served  # with nothing offered, no method was affordable
        if dropped := [why for tool in methods for why in budget_dropped(plan, tool).values()]:
            return _refusal(dropped)
    return None if plan.tool in served else MCP_MSG_PLAN_NOT_SERVED.format(tool=plan.tool, env_var=ENV_MCP_TOOLS)


async def web_run(tools: WebRouterTools, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """Plan ``prompt`` with the attached router and run it, or with ``dry_run`` only plan it."""
    try:
        return await _planned(tools, arguments)
    except BudgetExceededError as exc:
        if SKIP_ROUTE_REFUSED in exc.skipped.values():  # the operator's rule, not the budget
            raise
        raise ValueError(_refusal(exc.skipped.values())) from exc


async def _planned(tools: WebRouterTools, arguments: Mapping[str, Any]) -> dict[str, Any]:
    kwargs = tools.arguments(MCP_TOOL_WEB_RUN, arguments)
    caps = {name: positive_limit(kwargs, name, MCP_TOOL_WEB_RUN) for name in _CAPS if name in kwargs}
    budget = Budget(max_cost_usd=caps.get("max_cost_usd"), time_limit_s=caps.get("time_limit_s")) if caps else None
    prompt, goal = str(kwargs["prompt"]), kwargs.get("optimize_for")
    with call_deadline(caps.get("time_limit_s")):  # the call's own time limit covers its planning too
        # Only served methods are offered to the router; a plan can still land on one the allowlist leaves out,
        # when no offered method fits and the merge rule falls back to search. That plan is shown, never run.
        served = frozenset(usable(tools.served))  # a caller allowed fewer tools gets no others run through web_run
        plan = await tools.router.plan(prompt, budget=budget, allowed_tools=served, **goal_option(goal))
        blocked = await asyncio.to_thread(_blocked, plan, served)  # it may look a host's address up
        if kwargs.get("dry_run"):
            return {"dry_run": True, **_plan_payload(tools, plan), **({"not_served": blocked} if blocked else {})}
        if blocked:
            raise ValueError(blocked)
        await check_plan(plan.tool, plan.params)
        return await _ran(tools, plan, budget)


async def _ran(tools: WebRouterTools, plan: Plan, budget: Budget | None) -> dict[str, Any]:
    """``plan`` run, shaped as its method's own tool shapes it; a job still going after its wait, as a handle."""
    if plan.tool in _JOBS:
        return await _job_ran(tools, plan, budget)
    return _shaped(tools, await tools.router.run(plan, budget=budget), plan.prompt)


async def _job_ran(tools: WebRouterTools, plan: Plan, budget: Budget | None) -> dict[str, Any]:
    """A research or browse plan, started as its own tool starts one and waited for as that tool waits.

    The start is held to the call's own budget, never to the wait: a deadline is time the budget counts as left,
    so waiting under one turned away every backend whose p90 is longer than the wait -- every measured one.
    """
    note, wait = _JOBS[plan.tool], {MCP_TOOL_RESEARCH: tools.research_wait, MCP_TOOL_BROWSE: tools.browse_wait}
    job, response, waited = await tools.router.submit_planned(plan, budget, wait[plan.tool])
    if response is None:
        handle = tools.store.add(plan.tool, job=job).handle
        pending = shape_pending(job, handle, wait=waited, note=note)
        return {"tool": plan.tool, **pending, "decision": _shown(tools, job.decision or plan.decision)}
    return _shaped(tools, response, plan.prompt)


def _shaped(tools: WebRouterTools, response: RunResponse, prompt: str) -> dict[str, Any]:
    """A finished response, shaped as its method's own tool shapes it, its raw payload kept for ``fetch_raw``.

    With ``WEB_ROUTER_MCP_PAGE_VIEW=relevant``, one long page read shows its opening and the parts that match ``prompt``
    rather than only its start; its full text stays in the handle.
    """
    tool, shape = _SHAPERS[type(response)]
    # A browse payload can carry the session the agent ran in, so fetch_raw hands back its redacted copy.
    raw = redact(response.raw)[0] if tool == MCP_TOOL_BROWSE else response.raw
    if isinstance(response, ExtractResponse):
        request = prompt if tools.routing.relevant_view else None
        shaped = shape_read(tools.store.add, MCP_TOOL_WEB_RUN, response, request=request)
    else:
        shaped = shape(response, tools.store.add(MCP_TOOL_WEB_RUN, raw=raw).handle, budget=result_budget(tool))
    return {"tool": tool, **shaped, "decision": _shown(tools, response.decision)}


ROUTING_TOOLS: dict[str, Callable[[WebRouterTools, Mapping[str, Any]], Awaitable[dict[str, Any]]]] = {
    MCP_TOOL_WEB_RUN: web_run,
    MCP_TOOL_BUDGET_START: budget_start,
    MCP_TOOL_BUDGET_STATUS: budget_status,
}
"""The three routing tools, each a handler taking the session's tools, as :class:`WebRouterTools` registers them."""
