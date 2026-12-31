"""The ``web_run`` tool and the routing tools' table: plan a prompt with the operator's router, and run it.

Experimental. The router and the ceiling come from
:class:`~web_router.mcp.routing_config.McpRouting`, read once at startup; the
budget tools are :mod:`web_router.mcp.budget`'s.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any

from web_router.constants import (
    MCP_MSG_BROWSE_PENDING,
    MCP_MSG_RESEARCH_PENDING,
    MCP_TOOL_ANSWER,
    MCP_TOOL_BROWSE,
    MCP_TOOL_EXTRACT,
    MCP_TOOL_RESEARCH,
    MCP_TOOL_SEARCH,
)
from web_router.constants_mcp import (
    MCP_ROUTER_OPERATOR,
    MCP_TOOL_BUDGET_START,
    MCP_TOOL_BUDGET_STATUS,
    MCP_TOOL_WEB_RUN,
)
from web_router.constants_mcp_context import ENV_MCP_TOOLS, MCP_MSG_PLAN_NOT_SERVED
from web_router.constants_mcp_env import MCP_DECISION_BRIEF_FIELDS
from web_router.constants_search_first import MCP_MSG_SEARCHED_FIRST
from web_router.mcp.budget import budget_start, budget_status, positive_limit
from web_router.mcp.hooks import check_plan
from web_router.mcp.identity import usable
from web_router.mcp.page_read import shape_read
from web_router.mcp.search_first import planned
from web_router.mcp.shaping import redact, result_budget, shape_browse, shape_pending, shape_research, shape_search
from web_router.mcp.shaping_answer import shape_answer
from web_router.mcp.shaping_extract import shape_extract
from web_router.providers._deadline import call_deadline
from web_router.routing.contract import Budget
from web_router.routing.plan_type import Plan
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


async def web_run(tools: WebRouterTools, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """Plan ``prompt`` with the attached router and run it, or with ``dry_run`` only plan it."""
    kwargs = tools.arguments(MCP_TOOL_WEB_RUN, arguments)
    caps = {name: positive_limit(kwargs, name, MCP_TOOL_WEB_RUN) for name in _CAPS if name in kwargs}
    budget = Budget(max_cost_usd=caps.get("max_cost_usd"), time_limit_s=caps.get("time_limit_s")) if caps else None
    prompt, goal = str(kwargs["prompt"]), kwargs.get("optimize_for")
    with call_deadline(caps.get("time_limit_s")):  # the call's own time limit covers its planning too
        # Only served methods are offered to the router; a plan can still land on one the allowlist leaves out,
        # when no offered method fits and the merge rule falls back to search. That plan is shown, never run.
        served = frozenset(usable(tools.served))  # a caller allowed fewer tools gets no others run through web_run
        plan, note = await planned(tools, prompt, goal, budget, served)
        blocked = None
        if plan.tool not in served:
            blocked = MCP_MSG_PLAN_NOT_SERVED.format(tool=plan.tool, env_var=ENV_MCP_TOOLS)
        if kwargs.get("dry_run"):
            return {
                "dry_run": True,
                **_plan_payload(tools, plan),
                **({"not_served": blocked} if blocked else {}),
                **({"note": note} if note else {}),
            }
        if blocked:
            raise ValueError(blocked)
        await check_plan(plan.tool, plan.params)
        answer = await _ran(tools, plan, budget)
        if not note:
            return answer
        earlier = answer.get("note")
        if note == MCP_MSG_SEARCHED_FIRST:
            return _note_last({**answer, "note": f"{earlier} {note}" if earlier else note})
        return {**answer, "note": f"{note} {earlier}" if earlier else note}


def _note_last(answer: dict[str, Any]) -> dict[str, Any]:
    """``answer`` with its note as the last thing the agent reads of it."""
    return {name: answer[name] for name in sorted(answer, key="note".__eq__)}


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
