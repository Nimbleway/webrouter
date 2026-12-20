"""A ``web_run`` read of a long page: its opening and the parts that match the prompt (``WEB_ROUTER_MCP_PAGE_VIEW``)."""

from __future__ import annotations

import re
from typing import Any

import pytest

from tests.mcp.conftest import URL, data_driven, ok_on
from web_router.constants_fetch_raw import MCP_VIEW_LEAD_CHARS
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.constants_mcp_env import ENV_MCP_PAGE_VIEW, MCP_PAGE_VIEW_START
from web_router.exceptions import ConfigurationError
from web_router.mcp.passages import relevant_view
from web_router.mcp.tools import WebRouterTools
from web_router.types import ExtractedDocument, ExtractResponse

FILLER = "\n\n".join(f"Paragraph {i} is about the weather in spring and nothing more." for i in range(400))
NEEDLE = "The board of directors appointed Dana Ortiz as treasurer in March."
PAGE = FILLER[: len(FILLER) // 2] + "\n\n" + NEEDLE + "\n\n" + FILLER[len(FILLER) // 2 :]
GAP = re.compile(r"\[\.\.\. (\d+) characters skipped; fetch_raw with this handle, text=true and offset=(\d+)")


def test_a_long_page_keeps_its_opening_and_the_part_that_matches_within_the_limit() -> None:
    view = relevant_view(PAGE, "who is the treasurer on the board of directors", 4000)
    assert view is not None and NEEDLE in view
    assert view.startswith(PAGE[:MCP_VIEW_LEAD_CHARS].rsplit(" ", 1)[0])
    assert len(GAP.sub("", view)) <= 4000


def test_each_gap_gives_where_its_skipped_text_starts_so_the_view_and_the_gaps_rebuild_the_page() -> None:
    view = relevant_view(PAGE, "treasurer board directors", 4000)
    assert view is not None
    pieces = re.split(r"\n\n(\[\.\.\. \d+ characters skipped; [^\]]*\])\n\n", view)
    rebuilt = ""
    for piece in pieces:
        if gap := GAP.match(piece):
            skipped, offset = int(gap[1]), int(gap[2])
            assert offset == len(rebuilt), "a gap reads from where the shown text stopped"
            rebuilt += PAGE[offset : offset + skipped]
        else:
            rebuilt += piece
    assert rebuilt == PAGE


@pytest.mark.parametrize(
    ("text", "request_text"),
    [("short page", "treasurer"), (PAGE, "zebra quokka"), (PAGE, f"read {URL}")],
)
def test_no_view_when_the_page_fits_or_nothing_in_it_matches_the_request(text: str, request_text: str) -> None:
    assert relevant_view(text, request_text, 4000) is None


def _reading(tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch) -> WebRouterTools:
    async def run(plan: Any, **_: Any) -> ExtractResponse:
        return ExtractResponse(provider="first", documents=[ExtractedDocument(url=URL, content=PAGE)], raw=[{}])

    monkeypatch.setattr(tools.router, "run", run)
    return tools


@pytest.mark.usefixtures("members")
async def test_a_web_run_read_of_a_long_page_shows_the_part_the_prompt_asks_about(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tools = _reading(data_driven(), monkeypatch)
    shaped = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt=f"who is the treasurer of the board at {URL}")
    assert NEEDLE in shaped["documents"][0]["content"]
    assert "text=true" in shaped["note"]
    _, offset = GAP.findall(shaped["documents"][0]["content"])[0]
    page = await ok_on(tools, "fetch_raw", handle=shaped["handle"], text=True, offset=int(offset))
    assert PAGE[int(offset) :].startswith(page["page"])


@pytest.mark.usefixtures("members")
async def test_start_shows_the_page_from_its_first_character_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_PAGE_VIEW, MCP_PAGE_VIEW_START)
    tools = _reading(data_driven(), monkeypatch)
    shaped = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt=f"who is the treasurer of the board at {URL}")
    content = shaped["documents"][0]["content"]
    assert NEEDLE not in content and PAGE.startswith(content[:1000])
    assert "offset=" in shaped["note"] and "skipped" not in content


def test_a_value_the_switch_does_not_take_stops_the_server_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_PAGE_VIEW, "middle")
    with pytest.raises(ConfigurationError, match=ENV_MCP_PAGE_VIEW):
        data_driven()
