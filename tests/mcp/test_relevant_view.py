"""A ``web_run`` read of a long page: its opening and the parts that match the prompt (``WEB_ROUTER_MCP_PAGE_VIEW``)."""

from __future__ import annotations

import re
from typing import Any

import pytest

from tests.mcp.conftest import URL, data_driven, ok_on
from web_router.constants import ENV_MCP_MAX_CHARS, ENV_TAVILY_API_KEY, MCP_TOOL_FETCH_RAW
from web_router.constants_fetch_raw import MCP_MSG_RELEVANT_VIEW, MCP_VIEW_LEAD_CHARS
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.constants_mcp_env import ENV_MCP_PAGE_VIEW, MCP_PAGE_VIEW_START
from web_router.constants_vendors import VENDOR_MASK
from web_router.exceptions import ConfigurationError
from web_router.mcp.page_read import shape_read
from web_router.mcp.passages import relevant_view
from web_router.mcp.shaping import HandleStore, max_response_chars, render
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
    [
        ("short page", "treasurer"),
        (PAGE, "zebra quokka"),
        (PAGE, f"read {URL}"),
        (f"{NEEDLE}\n\n{FILLER}", "treasurer board directors"),
    ],
)
def test_no_view_when_the_page_fits_or_nothing_past_its_opening_matches(text: str, request_text: str) -> None:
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


KEY = "a-made-up-tavily-key-that-is-much-longer-than-its-mask"
QUOTED = "\n\n".join(f'Paragraph {i}: "the" "weather" "in" "spring".\n\n' + "filler " * 200 for i in range(40))


def _viewed(content: str, request: str) -> tuple[HandleStore, dict[str, Any]]:
    store = HandleStore()
    response = ExtractResponse(provider="p", documents=[ExtractedDocument(url=URL, content=content)], raw=[{}])
    return store, shape_read(store, MCP_TOOL_WEB_RUN, response, request=request)


def test_matches_in_the_opening_do_not_use_up_room_for_matches_further_down() -> None:
    page = "treasurer " * 150 + PAGE
    view = relevant_view(page, "treasurer", 3300)
    assert view is not None and NEEDLE in view


def test_a_cap_too_small_for_a_match_beside_the_opening_shows_the_start_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_MCP_MAX_CHARS, "2000")
    _, shaped = _viewed(PAGE, "treasurer board directors")
    assert PAGE.startswith(shaped["documents"][0]["content"][:500]) and "offset=" in shaped["note"]


@pytest.mark.parametrize("cap", [6000, 7000, 8000])
def test_a_view_with_many_gaps_and_escapes_is_whole_and_within_the_cap(
    monkeypatch: pytest.MonkeyPatch, cap: int
) -> None:
    monkeypatch.setenv(ENV_MCP_MAX_CHARS, str(cap))
    _, shaped = _viewed(QUOTED, "weather spring")
    assert len(render(shaped)) <= max_response_chars() and not shaped["truncated"]
    assert shaped["note"] == MCP_MSG_RELEVANT_VIEW
    content = shaped["documents"][0]["content"]
    skipped, offset = map(int, GAP.findall(content)[-1])
    assert content.rstrip().endswith("...]") and offset + skipped == len(QUOTED)


async def test_a_masked_credential_before_a_gap_does_not_shift_where_the_gap_reads_from(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_TAVILY_API_KEY, KEY)
    tools = data_driven()
    tools.store, shaped = _viewed(f"{KEY} {PAGE}", "treasurer board directors")
    content = shaped["documents"][0]["content"]
    offset = int(GAP.findall(content)[0][1])
    page = await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True, offset=offset)
    masked = f"{VENDOR_MASK} {PAGE}"
    assert masked[:offset] == content.split("\n\n[...")[0] and masked[offset:].startswith(page["page"])


def test_a_page_that_fits_whole_is_shown_whole_however_close_to_the_cap() -> None:
    page = PAGE[len(PAGE) // 2 - 3600 : len(PAGE) // 2 + 3600]
    _, shaped = _viewed(page, "treasurer board directors")
    assert shaped["documents"][0]["content"] == page and not shaped["truncated"]
