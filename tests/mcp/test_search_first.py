"""``WEB_ROUTER_MCP_SEARCH_FIRST=on``: ``web_run`` searches where its router picks research, unless asked by name."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from tests.mcp.conftest import data_driven, ok_on, routed
from web_router import prices
from web_router.constants import MCP_TOOL_EXTRACT, MCP_TOOL_RESEARCH, MCP_TOOL_SEARCH
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.constants_mcp_context import ENV_MCP_TOOLS
from web_router.constants_search_first import (
    ENV_MCP_SEARCH_FIRST,
    MCP_MSG_NO_RESEARCH,
    MCP_MSG_SEARCHED_FIRST,
    MCP_SEARCH_FIRST_ON,
)
from web_router.exceptions import ConfigurationError
from web_router.mcp import routing
from web_router.mcp.tools import WebRouterTools
from web_router.routing import _forms

LOOKUP = "SAPS annual report 2025 2026 personnel table"
"""A short lookup the shipped router reads as research."""
FACT = "who won the 2026 election"
PAGE = "Read https://example.com/a: the winner"

pytestmark = pytest.mark.usefixtures("members", "router_ready")


@pytest.fixture
def router_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    """Time for the first plan of a process, which reads the router's data and else ends as a plain search."""
    monkeypatch.setattr(_forms, "ROUTER_TIMEOUT_S", 5.0)


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch) -> WebRouterTools:
    monkeypatch.setenv(ENV_MCP_SEARCH_FIRST, MCP_SEARCH_FIRST_ON)
    return data_driven()


async def _run(tools: WebRouterTools, prompt: str, **arguments: Any) -> dict[str, Any]:
    return await ok_on(tools, MCP_TOOL_WEB_RUN, prompt=prompt, **arguments)


async def test_off_by_default_the_router_s_pick_runs() -> None:
    answer = await _run(data_driven(), LOOKUP)
    assert answer["tool"] == MCP_TOOL_RESEARCH and MCP_MSG_SEARCHED_FIRST not in answer.get("note", "")


async def test_no_router_ignores_search_first_and_the_research_prefix() -> None:
    tools = routed(**{ENV_MCP_SEARCH_FIRST: MCP_SEARCH_FIRST_ON})
    assert (await _run(tools, LOOKUP))["tool"] == MCP_TOOL_SEARCH
    assert (await _run(tools, f"Research: {LOOKUP}"))["tool"] == MCP_TOOL_SEARCH


async def test_a_prompt_the_router_would_research_is_searched_and_ends_by_saying_how_to_get_research(
    on: WebRouterTools,
) -> None:
    answer = await _run(on, LOOKUP)
    assert answer["tool"] == MCP_TOOL_SEARCH and answer["results"]
    assert list(answer)[-1] == "note" and answer["note"].endswith(MCP_MSG_SEARCHED_FIRST)


@pytest.mark.parametrize(
    "prefix", ["Research:", "research: ", " RESEARCH:  ", "**Research:** ", '"Research: ', "* research :\n"]
)
@pytest.mark.parametrize("request_", [LOOKUP, FACT, PAGE])
async def test_a_prompt_that_asks_by_name_is_researched_without_the_word(
    on: WebRouterTools, prefix: str, request_: str
) -> None:
    answer = await _run(on, prefix + request_)
    assert answer["tool"] == MCP_TOOL_RESEARCH and answer["query"] == request_
    assert "note" not in answer


@pytest.mark.parametrize(("prompt", "tool"), [(FACT, MCP_TOOL_SEARCH), (PAGE, MCP_TOOL_EXTRACT)])
async def test_other_prompts_run_as_before_and_say_nothing(on: WebRouterTools, prompt: str, tool: str) -> None:
    answer = await _run(on, prompt)
    assert answer["tool"] == tool and "note" not in answer


@pytest.mark.parametrize("prompt", [PAGE, FACT])
async def test_a_page_read_and_a_search_plan_the_same_call_on_and_off(
    on: WebRouterTools, monkeypatch: pytest.MonkeyPatch, prompt: str
) -> None:
    monkeypatch.delenv(ENV_MCP_SEARCH_FIRST)
    off = data_driven()
    plans = [await _run(tools, prompt, dry_run=True) for tools in (on, off)]
    routers_own = [{name: plan[name] for name in ("tool", "params", "providers")} for plan in plans]
    assert routers_own[0] == routers_own[1] and routers_own[0]["providers"]


@pytest.mark.parametrize("prompt", ["Research:", "**Research:** "])
async def test_the_word_alone_is_no_request(on: WebRouterTools, prompt: str) -> None:
    assert (await _run(on, prompt))["tool"] != MCP_TOOL_RESEARCH


async def test_how_to_get_research_comes_after_any_other_note(
    on: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def ran(*_: Any) -> dict[str, Any]:
        return {"tool": MCP_TOOL_SEARCH, "note": "Cut to fit.", "decision": None}

    monkeypatch.setattr(routing, "_ran", ran)
    answer = await _run(on, LOOKUP)
    assert list(answer.items())[-1] == ("note", f"Cut to fit. {MCP_MSG_SEARCHED_FIRST}")


async def test_a_limit_no_research_backend_fits_is_said_and_searched(
    on: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    def price(provider: str, method: str, mode: str | None = None) -> SimpleNamespace:
        usd = 1.0 if method == MCP_TOOL_RESEARCH else 0.001
        return SimpleNamespace(
            unit="per_1k", default=False, estimate_usd=usd, estimate_is_floor=False, mode=mode, latency_p50_s=None
        )

    monkeypatch.setattr(prices, "price", price)
    answer = await _run(on, f"Research: {FACT}", max_cost_usd=0.5)
    assert answer["tool"] == MCP_TOOL_SEARCH and answer["query"] == FACT and answer["note"] == MCP_MSG_NO_RESEARCH
    assert (await _run(on, f"Research: {FACT}", max_cost_usd=2.0))["tool"] == MCP_TOOL_RESEARCH


async def test_a_dry_run_shows_what_would_run(on: WebRouterTools) -> None:
    assert (await _run(on, f"Research: {LOOKUP}", dry_run=True))["tool"] == MCP_TOOL_RESEARCH
    answer = await _run(on, LOOKUP, dry_run=True)
    assert answer["tool"] == MCP_TOOL_SEARCH and answer["note"] == MCP_MSG_SEARCHED_FIRST


async def test_a_server_without_search_goes_on_researching(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_SEARCH_FIRST, MCP_SEARCH_FIRST_ON)
    monkeypatch.setenv(ENV_MCP_TOOLS, f"{MCP_TOOL_WEB_RUN},{MCP_TOOL_RESEARCH}")
    assert (await _run(data_driven(), LOOKUP))["tool"] == MCP_TOOL_RESEARCH


def test_the_tool_list_and_instructions_are_the_same_on_and_off(
    on: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENV_MCP_SEARCH_FIRST)
    off = data_driven()
    assert on.routing.search_first and not off.routing.search_first
    assert on.list_tools() == off.list_tools() and on.instructions() == off.instructions()


def test_a_value_the_switch_does_not_take_stops_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_SEARCH_FIRST, "maybe")
    with pytest.raises(ConfigurationError, match=ENV_MCP_SEARCH_FIRST):
        data_driven()
