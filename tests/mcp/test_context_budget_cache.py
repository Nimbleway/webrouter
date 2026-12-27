"""What the tool list costs a model's context every turn where the server has a cache."""

from __future__ import annotations

import pytest

from tests.mcp.tool_size import listed_by, size_of
from web_router.constants_cache import CACHE_ENV
from web_router.mcp.routing_config import McpRouting
from web_router.mcp.tools import WebRouterTools

CACHED_TOOL_LIST_BUDGET = 28_270
"""The whole list's bytes where the server has a cache: ``max_age`` on ``search``, ``extract`` and ``answer`` takes
the data-driven router's list to 28,070, with ``diffbot`` and ``web_run``'s ``optimize_for``, and the budget holds the
130 bytes ``optimize_for`` adds to the other list budgets, and the 80 of the ``_meta`` that asks Claude Code to load
two tools at the start. A server without a cache never sends them."""

CACHED_TOOL_BUDGET = 3_110
"""The largest tool's bytes where the server has a cache: ``search`` with ``max_age`` is 3,081."""


def test_the_tool_list_with_a_cache_stays_inside_its_budget(every_key: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(CACHE_ENV, "memory")
    listed = listed_by(WebRouterTools(routing=McpRouting(router="data-driven", router_config={"browse": True})))

    sizes = {tool["name"]: size_of(tool) for tool in listed}
    assert size_of(listed) <= CACHED_TOOL_LIST_BUDGET, f"{size_of(listed)} bytes; per tool: {sizes}"
    assert max(sizes.values()) <= CACHED_TOOL_BUDGET, sizes
