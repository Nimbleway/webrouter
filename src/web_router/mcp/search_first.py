"""Which method a ``web_run`` prompt runs: its router's pick, unless that is research and a search is to come first.

Kept out of :mod:`web_router.mcp.routing`, which runs the plan.
"""

from __future__ import annotations

import re
from functools import partial
from typing import TYPE_CHECKING

from web_router.constants import MCP_TOOL_RESEARCH, MCP_TOOL_SEARCH
from web_router.constants_search_first import MCP_MSG_NO_RESEARCH, MCP_MSG_SEARCHED_FIRST
from web_router.routing.contract import Budget, OptimizeFor, ToolName
from web_router.routing.goal import goal_option
from web_router.routing.plan_type import Plan

if TYPE_CHECKING:
    from web_router.mcp.tools import WebRouterTools

_RESEARCH: ToolName = "research"
_SEARCH: ToolName = "search"

_ASKED = re.compile(r"[\s\"'*]*research\s*:[\s*]*", re.IGNORECASE)
"""``RESEARCH_PREFIX`` at the start of a prompt, in any case of letters, with any spaces, quotes or bold marks."""


async def planned(
    tools: WebRouterTools, prompt: str, goal: OptimizeFor | None, budget: Budget | None, served: frozenset[str]
) -> tuple[Plan, str]:
    """The plan ``prompt`` runs, and why it is not the research job it would have been: ``""`` when nothing changed."""
    plan_with = partial(tools.router.plan, budget=budget, **goal_option(goal))
    if not tools.routing.search_first or not {MCP_TOOL_SEARCH, MCP_TOOL_RESEARCH} <= served:
        return await plan_with(prompt, allowed_tools=served), ""
    if request := _asked_by_name(prompt):
        # Pinned: offered research alone, the router still searches a prompt it reads as a page to open.
        plan = await plan_with(request, tool=_RESEARCH, allowed_tools=served)
        if not plan.providers.get(_RESEARCH):
            others = served - {MCP_TOOL_RESEARCH}
            return await plan_with(request, allowed_tools=others), MCP_MSG_NO_RESEARCH
        return plan, ""
    plan = await plan_with(prompt, allowed_tools=served)
    if plan.tool != MCP_TOOL_RESEARCH:
        return plan, ""
    return await plan_with(prompt, tool=_SEARCH, allowed_tools=served), MCP_MSG_SEARCHED_FIRST


def _asked_by_name(prompt: str) -> str:
    """What follows ``Research:`` at the start of ``prompt``; ``""`` when it does not start with it."""
    asked = _ASKED.match(prompt)
    return prompt[asked.end() :].strip() if asked else ""
