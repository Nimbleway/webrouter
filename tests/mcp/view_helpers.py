"""Long pages, and the tools that read and shape them, for the page view tests."""

from __future__ import annotations

import re
from typing import Any

import pytest

from tests.mcp.conftest import URL, ok_on
from web_router.constants import MCP_TOOL_FETCH_RAW
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.mcp.page_read import shape_read
from web_router.mcp.shaping import HandleStore
from web_router.mcp.tools import WebRouterTools
from web_router.types import ExtractedDocument, ExtractResponse

FILLER = "\n\n".join(f"Paragraph {i} is about the weather in spring and nothing more." for i in range(400))
NEEDLE = "The board of directors appointed Dana Ortiz as treasurer in March."
PAGE = FILLER[: len(FILLER) // 2] + "\n\n" + NEEDLE + "\n\n" + FILLER[len(FILLER) // 2 :]
GAP = re.compile(r"\[\.\.\. (\d+) characters skipped; fetch_raw with this handle, text=true and offset=(\d+)")
GAP_SPLIT = re.compile(r"\n\n(\[\.\.\. \d+ characters skipped; [^\]]*\])\n\n")
KEY = "a-made-up-tavily-key-that-is-much-longer-than-its-mask"
QUOTED = "\n\n".join(f"Paragraph {i}: the weather in spring. " + '"a" ' * 150 + "filler " * 60 for i in range(60))
SECTIONS = "\n\n".join(
    f"Section {i} covers routine housekeeping notes for the quarter and little else of interest." for i in range(400)
)
PLAN = "Team plan: 49 dollars per seat each month."
POLICY = "See our pricing policy page for refunds."


def reading(tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch, content: str = PAGE) -> WebRouterTools:
    async def run(plan: Any, **_: Any) -> ExtractResponse:
        return ExtractResponse(provider="first", documents=[ExtractedDocument(url=URL, content=content)], raw=[{}])

    monkeypatch.setattr(tools.router, "run", run)
    return tools


async def text_from(tools: WebRouterTools, handle: str, offset: int, size: int) -> str:
    text = ""
    while len(text) < size:
        page = await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=handle, text=True, offset=offset + len(text))
        text += page["page"]
    return text[:size]


def viewed(content: str, request: str) -> tuple[HandleStore, dict[str, Any]]:
    store = HandleStore()
    response = ExtractResponse(provider="p", documents=[ExtractedDocument(url=URL, content=content)], raw=[{}])
    return store, shape_read(store.add, MCP_TOOL_WEB_RUN, response, request=request)


def with_plan(policy: str) -> str:
    at = SECTIONS.rindex("\n\n", 0, 2900)
    page = f"{SECTIONS[:at]}\n\n{PLAN}{SECTIONS[at:]}"
    return f"{page[:30_000]}{policy}{page[30_000:]}"
