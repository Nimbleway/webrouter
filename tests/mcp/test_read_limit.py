"""A ``web_run`` page read has one overall time limit; a search keeps only the limits the caller set."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from tests.mcp.conftest import MEMBERS, URL, data_driven, outcome
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.constants_mcp_router import MCP_READ_LIMIT_S
from web_router.mcp import routing
from web_router.mcp.tools import WebRouterTools
from web_router.providers._deadline import current_deadline
from web_router.registry import get_extract_provider_class
from web_router.types import ExtractedDocument, ExtractResponse


def _seen(monkeypatch: pytest.MonkeyPatch, tools: WebRouterTools) -> list[float | None]:
    limits: list[float | None] = []

    async def run(plan: Any, **_: Any) -> ExtractResponse:
        deadline = current_deadline()
        limits.append(None if deadline is None else deadline.seconds)
        return ExtractResponse(provider="first", documents=[ExtractedDocument(url=URL, content="text")], raw=[{}])

    monkeypatch.setattr(tools.router, "run", run)
    return limits


@pytest.mark.usefixtures("members")
@pytest.mark.parametrize(
    ("arguments", "limit"),
    [
        ({"prompt": f"Read {URL}"}, MCP_READ_LIMIT_S),
        ({"prompt": f"Read {URL}", "time_limit_s": 5}, 5),
        ({"prompt": "who won the 2026 election"}, None),
    ],
)
async def test_only_a_page_read_has_the_limit_and_a_shorter_one_holds(
    monkeypatch: pytest.MonkeyPatch, arguments: dict[str, Any], limit: float | None
) -> None:
    tools = data_driven()
    limits = _seen(monkeypatch, tools)
    failed, message = await outcome(tools, MCP_TOOL_WEB_RUN, **arguments)
    assert not failed, message
    assert limits == [limit]


@pytest.mark.usefixtures("members")
async def test_a_read_that_never_ends_is_given_up_on_and_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routing, "MCP_READ_LIMIT_S", 0.3)
    tools = data_driven()

    async def never(*_: Any, **__: Any) -> None:
        await asyncio.sleep(30)

    for name in MEMBERS:
        monkeypatch.setattr(get_extract_provider_class(name), "_aextract", never)
    failed, message = await asyncio.wait_for(outcome(tools, MCP_TOOL_WEB_RUN, prompt=f"Read {URL}"), 5)
    assert failed and "0.3" in str(message), message
