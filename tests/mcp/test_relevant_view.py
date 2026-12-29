"""A ``web_run`` read of a long page: its opening and the parts that match the prompt (``WEB_ROUTER_MCP_PAGE_VIEW``)."""

from __future__ import annotations

import re
from typing import Any

import pytest

from tests.mcp.conftest import URL, data_driven, ok_on
from web_router.constants import ENV_MCP_MAX_CHARS, ENV_TAVILY_API_KEY, MCP_TOOL_EXTRACT, MCP_TOOL_FETCH_RAW
from web_router.constants_fetch_raw import MCP_MSG_RELEVANT_VIEW, MCP_VIEW_LEAD_CHARS
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.constants_mcp_env import ENV_MCP_PAGE_VIEW, MCP_PAGE_VIEW_RELEVANT
from web_router.constants_mcp_raw import MCP_MSG_RAW_HINT_VIEW, MCP_MSG_RAW_NOT_SERVED
from web_router.constants_vendors import VENDOR_MASK
from web_router.exceptions import ConfigurationError
from web_router.mcp.identity import Principal
from web_router.mcp.page_read import shape_read
from web_router.mcp.passages import relevant_view
from web_router.mcp.server import call_tool
from web_router.mcp.shaping import HandleStore, max_response_chars, render
from web_router.mcp.tools import WebRouterTools
from web_router.types import ExtractedDocument, ExtractResponse

FILLER = "\n\n".join(f"Paragraph {i} is about the weather in spring and nothing more." for i in range(400))
NEEDLE = "The board of directors appointed Dana Ortiz as treasurer in March."
PAGE = FILLER[: len(FILLER) // 2] + "\n\n" + NEEDLE + "\n\n" + FILLER[len(FILLER) // 2 :]
GAP = re.compile(r"\[\.\.\. (\d+) characters skipped; fetch_raw with this handle, text=true and offset=(\d+)")
GAP_SPLIT = re.compile(r"\n\n(\[\.\.\. \d+ characters skipped; [^\]]*\])\n\n")


def test_a_long_page_keeps_its_opening_and_the_part_that_matches_within_the_limit() -> None:
    view = relevant_view(PAGE, "who is the treasurer on the board of directors", 4000)
    assert view is not None and NEEDLE in view
    assert view.startswith(PAGE[:MCP_VIEW_LEAD_CHARS].rsplit(" ", 1)[0])
    assert len(GAP.sub("", view)) <= 4000


@pytest.mark.parametrize(
    ("text", "request_text"),
    [
        ("short page", "treasurer"),
        (PAGE, "zebra quokka"),
        (f"{PAGE} example", f"read {URL}"),
        (f"{NEEDLE}\n\n{FILLER}", "treasurer board directors"),
    ],
)
def test_no_view_when_the_page_fits_or_nothing_past_its_opening_matches(text: str, request_text: str) -> None:
    assert relevant_view(text, request_text, 4000) is None


def _reading(tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch, content: str = PAGE) -> WebRouterTools:
    async def run(plan: Any, **_: Any) -> ExtractResponse:
        return ExtractResponse(provider="first", documents=[ExtractedDocument(url=URL, content=content)], raw=[{}])

    monkeypatch.setattr(tools.router, "run", run)
    return tools


async def _text_from(tools: WebRouterTools, handle: str, offset: int, size: int) -> str:
    text = ""
    while len(text) < size:
        page = await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=handle, text=True, offset=offset + len(text))
        text += page["page"]
    return text[:size]


@pytest.mark.usefixtures("members")
async def test_a_gapped_view_is_truncated_and_fetch_raw_rebuilds_the_page_from_its_gaps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_MCP_PAGE_VIEW, MCP_PAGE_VIEW_RELEVANT)
    tools = _reading(data_driven(), monkeypatch)
    shaped = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt=f"who is the treasurer of the board at {URL}")
    assert shaped["truncated"] is True and "text=true" in shaped["note"]
    assert NEEDLE in shaped["documents"][0]["content"]
    rebuilt = ""
    for piece in GAP_SPLIT.split(shaped["documents"][0]["content"]):
        gap = GAP.match(piece)
        rebuilt += await _text_from(tools, shaped["handle"], int(gap[2]), int(gap[1])) if gap else piece
    assert rebuilt == PAGE


@pytest.mark.usefixtures("members")
async def test_a_caller_without_fetch_raw_sees_the_parts_and_no_pointer_to_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_PAGE_VIEW, MCP_PAGE_VIEW_RELEVANT)
    tools = _reading(data_driven(), monkeypatch)
    caller = Principal("caller", frozenset({MCP_TOOL_WEB_RUN, MCP_TOOL_EXTRACT}))
    arguments = {"prompt": f"who is the treasurer of the board at {URL}"}
    result = await call_tool(tools, MCP_TOOL_WEB_RUN, arguments, caller)
    shaped = result.structured_content or {}
    content = shaped["documents"][0]["content"]
    assert NEEDLE in content and "characters skipped ...]" in content and shaped["truncated"] is True
    assert "fetch_raw" not in result.content[0].text  # type: ignore[union-attr]
    assert shaped["note"] == MCP_MSG_RELEVANT_VIEW + MCP_MSG_RAW_NOT_SERVED


@pytest.mark.usefixtures("members")
async def test_a_web_run_read_returned_whole_is_not_truncated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_PAGE_VIEW, MCP_PAGE_VIEW_RELEVANT)
    tools = _reading(data_driven(), monkeypatch, content=PAGE[:3000])
    shaped = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt=f"who is the treasurer of the board at {URL}")
    assert shaped["truncated"] is False
    assert shaped["documents"][0]["content"] == PAGE[:3000]


async def test_a_key_loaded_between_two_gaps_refuses_the_second_until_the_reader_restarts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tools = data_driven()
    at = PAGE.index(NEEDLE) - 3000
    page = f"{PAGE[:at]}{KEY}{PAGE[at:]}"
    tools.store, shaped = _viewed(page, "treasurer board directors")
    first, second = (int(offset) for _, offset in GAP.findall(shaped["documents"][0]["content"]))
    monkeypatch.setenv(ENV_TAVILY_API_KEY, KEY)
    arguments = {"handle": shaped["handle"], "text": True}
    await ok_on(tools, MCP_TOOL_FETCH_RAW, **arguments, offset=first, max_chars=100)
    refused = await call_tool(tools, MCP_TOOL_FETCH_RAW, {**arguments, "offset": second})
    assert refused.is_error and f"offset {at}:" in refused.content[0].text  # type: ignore[union-attr]
    restarted = await ok_on(tools, MCP_TOOL_FETCH_RAW, **arguments, offset=at)
    continued = await ok_on(tools, MCP_TOOL_FETCH_RAW, **arguments, offset=restarted["next_offset"])
    masked = page.replace(KEY, VENDOR_MASK)
    assert masked[at:].startswith(restarted["page"] + continued["page"])


def test_a_match_the_start_already_shows_keeps_the_start() -> None:
    page = f"{FILLER[:1600]}\n\n## Allocation\n\n{'x ' * 380}\n\nThe approved amount is 470 euros.\n\n{FILLER}"
    _, shaped = _viewed(page, "What is the allocation?")
    content = shaped["documents"][0]["content"]
    assert "470 euros" in content and "skipped" not in content


SECTIONS = "\n\n".join(
    f"Section {i} covers routine housekeeping notes for the quarter and little else of interest." for i in range(400)
)
PLAN = "Team plan: 49 dollars per seat each month."
POLICY = "See our pricing policy page for refunds."


def _with_plan(policy: str) -> str:
    at = SECTIONS.rindex("\n\n", 0, 2900)
    page = f"{SECTIONS[:at]}\n\n{PLAN}{SECTIONS[at:]}"
    return f"{page[:30_000]}{policy}{page[30_000:]}"


def test_the_room_one_far_match_leaves_shows_more_of_the_start() -> None:
    _, shaped = _viewed(_with_plan(f"\n\n{POLICY}\n\n"), "what is the pricing of each tier")
    content = shaped["documents"][0]["content"]
    assert PLAN in content and POLICY in content and shaped["truncated"] is True
    assert len(render(shaped)) <= max_response_chars()


def test_without_the_far_match_the_start_is_shown() -> None:
    _, shaped = _viewed(_with_plan(""), "what is the pricing of each tier")
    content = shaped["documents"][0]["content"]
    assert PLAN in content and "skipped" not in content


@pytest.mark.usefixtures("members")
async def test_by_default_a_page_shows_from_its_first_character(monkeypatch: pytest.MonkeyPatch) -> None:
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
QUOTED = "\n\n".join(f"Paragraph {i}: the weather in spring. " + '"a" ' * 150 + "filler " * 60 for i in range(60))


def _viewed(content: str, request: str) -> tuple[HandleStore, dict[str, Any]]:
    store = HandleStore()
    response = ExtractResponse(provider="p", documents=[ExtractedDocument(url=URL, content=content)], raw=[{}])
    return store, shape_read(store.add, MCP_TOOL_WEB_RUN, response, request=request)


def test_a_server_whose_fetch_raw_pages_no_text_shows_the_start_and_never_points_at_text_pages() -> None:
    response = ExtractResponse(provider="p", documents=[ExtractedDocument(url=URL, content=PAGE)], raw=[{}])
    shaped = shape_read(HandleStore().add, MCP_TOOL_WEB_RUN, response, request="treasurer board", text_pages=False)
    assert shaped["truncated"] and PAGE.startswith(shaped["documents"][0]["content"][:500])
    assert "text=true" not in render(shaped)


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


@pytest.mark.parametrize("cap", [6000, 8000])
def test_a_view_with_many_gaps_and_escapes_is_whole_and_within_the_cap(
    monkeypatch: pytest.MonkeyPatch, cap: int
) -> None:
    monkeypatch.setenv(ENV_MCP_MAX_CHARS, str(cap))
    _, shaped = _viewed(QUOTED, "weather spring")
    assert len(render(shaped)) <= max_response_chars() and shaped["truncated"]
    assert shaped["note"] == MCP_MSG_RELEVANT_VIEW + MCP_MSG_RAW_HINT_VIEW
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
