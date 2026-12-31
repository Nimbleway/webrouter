"""A long ``extract`` leaves out the addresses of links and images, and pages the text it showed."""

from __future__ import annotations

from typing import Any

import pytest

from tests.mcp.conftest import ok_on
from web_router.client import AsyncWebRouter
from web_router.constants import MCP_TOOL_EXTRACT, MCP_TOOL_FETCH_RAW
from web_router.constants_fetch_raw import MCP_MSG_NO_ADDRESSES
from web_router.constants_mcp_raw import MCP_MSG_RAW_HINT_ADDRESSES, MCP_MSG_RAW_NOT_SERVED
from web_router.mcp.identity import Principal
from web_router.mcp.page_links import without_addresses
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools
from web_router.types import ExtractedDocument, ExtractResponse

URL = "https://example.com/a"
ADDRESS = "https://example.com/a/very/long/path/to/section"
MENU = "\n".join(f"*   [Section {i}]({ADDRESS}/{i}?ref=menu)" for i in range(200))
PROSE = "\n\n".join(f"Paragraph {i} is about the weather in spring and nothing more." for i in range(400))
RAW = [{"content": MENU}]


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("see [the report](https://example.com/r.pdf) now", "see the report now"),
        ("[a](/b) [c](#d) [e](../f) [g](mailto:h@example.com)", "a c e g"),
        ('[title](https://example.com/x "Title")', "title"),
        ('[Q3](https://example.com/x "Third quarter, 4,217 units")', "Q3 (Third quarter, 4,217 units)"),
        ("[Q3](https://example.com/x 'Third quarter')", "Q3 (Third quarter)"),
        ('![chart](https://example.com/c.png "Sales by region")', "chart (Sales by region)"),
        ('[Q3 results](https://example.com/x "Q3")', "Q3 results"),
        ("[[1]](https://en.example.org/wiki/X#cite_note-1)", "[1]"),
        ("[paper](https://example.com/a_(b)_c)", "paper"),
        ("a ![a chart of 4,217 units](https://example.com/c.png) b", "a a chart of 4,217 units b"),
        ("[![logo](https://example.com/l.png)](https://example.com/)", "logo"),
        ("[![logo](https://example.com/l.png)Home](https://example.com/)", "logo Home"),
        ("[10](https://example.com/10)[11](https://example.com/11)", "10 11"),
        ("![one](https://example.com/1.png)![two](https://example.com/2.png)", "one two"),
        ("critical 9.1[CVE-2026-1](https://example.com/1)2 days ago", "critical 9.1 CVE-2026-1 2 days ago"),
        ("[Wien](https://example.com/w)and [dog](https://example.com/dog)!", "Wien and dog!"),
        ("[cat](https://example.com/cat)s", "cat s"),
        ("[\n\nLatest\n\n17 December](https://example.com/latest)", "Latest\n\n17 December"),
        ("handlers[name](event) and f[0](x)", "handlers[name](event) and f[0](x)"),
        ("plain https://example.com/page stays", "plain https://example.com/page stays"),
        ("[open [ (https://example.com)", "[open [ (https://example.com)"),
        ("write `[docs](https://example.com)` here", "write `[docs](https://example.com)` here"),
        ("``a ` [b](/c)`` [d](/e)", "``a ` [b](/c)`` d"),
        ("```md\n[docs](/d)\n![i](/i.png)\n```\n[after](/a)", "```md\n[docs](/d)\n![i](/i.png)\n```\nafter"),
        ("~~~\n[docs](/d)\n~~~\n[after](/a)", "~~~\n[docs](/d)\n~~~\nafter"),
        ("```[docs](/d)``` [after](/a)", "```[docs](/d)``` after"),
        ("``` " + ("x" * 5000) + " [after](/a)", "``` " + ("x" * 5000) + " after"),
        ("[`run()`](https://example.com/run) and `x`", "`run()` and `x`"),
        (r"\[docs](https://example.com)", r"\[docs](https://example.com)"),
        (r"[a \] b](https://example.com)", r"a \] b"),
        (r"![a \] b](https://example.com/i.png)", r"a \] b"),
        ("[paper](https://example.com/a_(b_(c)))", "paper"),
    ],
)
def test_links_and_images_keep_their_words_apart_and_lose_their_addresses(text: str, shown: str) -> None:
    assert without_addresses(text) == shown


def _reading(monkeypatch: pytest.MonkeyPatch, *contents: str, page_format: Any = "markdown") -> WebRouterTools:
    tools = WebRouterTools(AsyncWebRouter("auto"))
    documents = [ExtractedDocument(url=URL, content=content, format=page_format) for content in contents]

    async def extract(**_: Any) -> ExtractResponse:
        return ExtractResponse(provider="fake", documents=documents, raw=RAW)

    monkeypatch.setattr(tools.router, "extract", extract)
    return tools


@pytest.mark.usefixtures("no_keys")
async def test_a_page_that_fits_keeps_its_links(monkeypatch: pytest.MonkeyPatch) -> None:
    content = "see [the report](https://example.com/r.pdf)"
    shaped = await ok_on(_reading(monkeypatch, content), MCP_TOOL_EXTRACT, urls=[URL])
    assert shaped["documents"][0]["content"] == content and "note" not in shaped


@pytest.mark.usefixtures("no_keys")
async def test_a_page_that_fits_once_its_addresses_are_out_is_shown_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    shaped = await ok_on(_reading(monkeypatch, MENU), MCP_TOOL_EXTRACT, urls=[URL])
    content = shaped["documents"][0]["content"]
    assert not shaped["truncated"] and shaped["note"] == (MCP_MSG_NO_ADDRESSES + MCP_MSG_RAW_HINT_ADDRESSES).strip()
    assert content.endswith("Section 199") and "https" not in content


@pytest.mark.usefixtures("no_keys")
async def test_the_rest_is_paged_from_the_text_that_was_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    tools = _reading(monkeypatch, MENU + "\n\n" + PROSE)
    shaped = await ok_on(tools, MCP_TOOL_EXTRACT, urls=[URL])
    offset: int | None = int(shaped["note"].split("offset=")[1].split()[0])
    whole = shaped["documents"][0]["content"][:offset]
    assert shaped["truncated"]
    while offset is not None:
        page = await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True, offset=offset)
        whole, offset = whole + page["page"], page.get("next_offset")
    assert whole == without_addresses(MENU + "\n\n" + PROSE)


@pytest.mark.usefixtures("no_keys")
async def test_the_addresses_are_in_the_untouched_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    tools = _reading(monkeypatch, MENU)
    shaped = await ok_on(tools, MCP_TOOL_EXTRACT, urls=[URL])
    assert (await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"]))["raw"] == RAW


@pytest.mark.usefixtures("no_keys")
async def test_several_long_pages_leave_their_addresses_out_too(monkeypatch: pytest.MonkeyPatch) -> None:
    shaped = await ok_on(_reading(monkeypatch, MENU, PROSE), MCP_TOOL_EXTRACT, urls=[URL, f"{URL}/b"])
    assert shaped["truncated"] and ADDRESS not in str(shaped["documents"])


@pytest.mark.usefixtures("no_keys")
@pytest.mark.parametrize("page_format", ["html", "text"])
async def test_a_page_read_as_html_or_text_stays_as_it_came(monkeypatch: pytest.MonkeyPatch, page_format: str) -> None:
    tools = _reading(monkeypatch, MENU, page_format=page_format)
    shaped = await ok_on(tools, MCP_TOOL_EXTRACT, urls=[URL], format=page_format)
    assert ADDRESS in shaped["documents"][0]["content"] and MCP_MSG_NO_ADDRESSES not in shaped["note"]


@pytest.mark.usefixtures("no_keys")
async def test_a_caller_without_fetch_raw_is_not_sent_to_it(monkeypatch: pytest.MonkeyPatch) -> None:
    tools = _reading(monkeypatch, MENU)
    caller = Principal("caller", frozenset({MCP_TOOL_EXTRACT}))
    result = await call_tool(tools, MCP_TOOL_EXTRACT, {"urls": [URL]}, caller)
    note = (result.structured_content or {})["note"]
    assert note == (MCP_MSG_NO_ADDRESSES + MCP_MSG_RAW_NOT_SERVED).strip()
