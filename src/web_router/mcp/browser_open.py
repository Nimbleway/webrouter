"""Open a browser and return the MCP session handle."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from web_router.constants import (
    MCP_ARG_PROVIDER,
    MCP_ARG_SESSION_ID,
    MCP_BROWSER_SESSION_TIMEOUT_LIMIT,
    MCP_MSG_BROWSER_LOWERED,
    MCP_MSG_BROWSER_OPENED,
    MCP_TOOL_BROWSER_OPEN,
)
from web_router.mcp.browser_profiles import profile_kwargs
from web_router.mcp.browsers import require_playwright
from web_router.mcp.budget import browser_charged
from web_router.mcp.shaping import vendor_fields

if TYPE_CHECKING:
    from web_router.mcp.tools import WebRouterTools


async def open_browser_tool(tools: WebRouterTools, arguments: Mapping[str, Any]) -> dict[str, Any]:
    kwargs = tools.arguments(MCP_TOOL_BROWSER_OPEN, arguments)
    kwargs.update(profile_kwargs(tools.browser_profiles, arguments))
    # Sent unset, and never past the library's own default, so a session a
    # conversation forgets still ends on the backend's side whatever happens
    # to this process -- but only to a backend that maps a lifetime, or a
    # custom one without it would refuse every open.
    backend = tools.router.get_browser_provider(kwargs.get(MCP_ARG_PROVIDER))
    if "timeout" in type(backend).supported_parameters:
        kwargs.setdefault("timeout", MCP_BROWSER_SESSION_TIMEOUT_LIMIT)
    lowered: list[str] = []
    for name in ("timeout", "idle_timeout"):
        lower(kwargs, name, MCP_BROWSER_SESSION_TIMEOUT_LIMIT, lowered)
    require_playwright()
    with browser_charged(tools.router, kwargs):
        session_id = await tools.browsers.open(lambda: tools.router.open_browser(**kwargs))
    return {
        MCP_ARG_SESSION_ID: session_id,
        **vendor_fields(tools.browsers.provider_of(session_id)),
        "state": "open",
        "note": noted(MCP_MSG_BROWSER_OPENED.format(idle=tools.browsers.idle_timeout), lowered),
    }


def lower(kwargs: dict[str, Any], name: str, limit: float, lowered: list[str]) -> None:
    """Lower ``kwargs[name]`` to ``limit`` when it is a number past it, and say so in ``lowered``.

    Anything that is not a number is left for the library's validation to refuse.
    """
    value = kwargs.get(name)
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > limit:
        kwargs[name] = type(value)(limit)
        lowered.append(MCP_MSG_BROWSER_LOWERED.format(name=name, value=value, limit=limit))


def noted(note: str, lowered: list[str]) -> str:
    return " ".join(part for part in (note, *lowered) if part)
