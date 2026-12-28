"""``fetch_raw(text=true)`` when a key loads mid-read, when ``text`` is no boolean, and between callers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.mcp.conftest import ok_on, outcome
from tests.mcp.env_helpers import write
from tests.mcp.identity_helpers import (
    ALICE,
    BOB,
    KEY,
    call,
    factory,
    keyed_fixture,  # noqa: F401  # the fixture, by its name
    replica,
    running,
)
from web_router.client import AsyncWebRouter
from web_router.constants import (
    ENV_BRAVE_API_KEY,
    ENV_TAVILY_API_KEY,
    MCP_TOOL_EXTRACT,
    MCP_TOOL_FETCH_RAW,
    MCP_TOOL_LOAD_ENV,
)
from web_router.constants_vendors import VENDOR_MASK
from web_router.mcp.http_identity import PrincipalTools
from web_router.mcp.identity import Principal
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools
from web_router.types import ExtractedDocument, ExtractResponse

EARLY = "a-made-up-tavily-key-that-is-much-longer-than-its-mask"
LATE = "a-made-up-brave-key-that-is-much-longer-than-its-mask"
URL = "https://example.com/a"
WORDS = " ".join(f"w{i}" for i in range(12_000))
RAW = [{"url": URL, "html": "<p>page</p>"}]


def _serve(monkeypatch: pytest.MonkeyPatch, tools: WebRouterTools, content: str) -> WebRouterTools:
    async def extract(urls: list[str], **_: Any) -> ExtractResponse:
        documents = [ExtractedDocument(url=url, content=content) for url in urls]
        return ExtractResponse(provider="fake", documents=documents, raw=RAW)

    monkeypatch.setattr(tools.router, "extract", extract)
    return tools


def _offset(shaped: dict[str, Any]) -> int:
    return int(shaped["note"].split("offset=")[1].split()[0])


async def _load(tools: WebRouterTools, path: Path, **keys: str) -> None:
    write(path, "".join(f"{name}={value}\n" for name, value in keys.items()))
    assert (await ok_on(tools, MCP_TOOL_LOAD_ENV, path=str(path)))["loaded"] == list(keys)


async def _rest(tools: WebRouterTools, handle: str, offset: int) -> str:
    read = ""
    while True:
        page = await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=handle, text=True, offset=offset)
        read += page["page"]
        if "next_offset" not in page:
            return read
        offset = page["next_offset"]


async def test_a_key_loaded_between_a_cut_read_and_its_continuation_asks_to_restart_where_the_text_moved(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = _serve(monkeypatch, WebRouterTools(AsyncWebRouter("auto")), f"intro {EARLY} {WORDS}")
    shaped = await ok_on(tools, MCP_TOOL_EXTRACT, urls=[URL])
    offset = _offset(shaped)
    await _load(tools, isolated_home / ".env", **{ENV_TAVILY_API_KEY: EARLY})

    for _ in range(2):
        failed, message = await outcome(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True, offset=offset)
        assert failed and f"offset {offset} no longer" in message and "offset 6:" in message

    assert await _rest(tools, shaped["handle"], 6) == f"{VENDOR_MASK} {WORDS}"


async def test_a_short_page_before_the_moved_text_keeps_the_old_offset_refused(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = _serve(monkeypatch, WebRouterTools(AsyncWebRouter("auto")), f"intro {EARLY} {WORDS}")
    shaped = await ok_on(tools, MCP_TOOL_EXTRACT, urls=[URL])
    offset = _offset(shaped)
    await _load(tools, isolated_home / ".env", **{ENV_TAVILY_API_KEY: EARLY})

    page = await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True, offset=0, max_chars=6)
    assert page["page"] == "intro " and page["next_offset"] == 6

    failed, message = await outcome(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True, offset=offset)
    assert failed and "offset 6:" in message
    assert await _rest(tools, shaped["handle"], 6) == f"{VENDOR_MASK} {WORDS}"


async def test_a_key_loaded_that_only_appears_after_the_cut_leaves_the_continuation_where_it_was(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = _serve(monkeypatch, WebRouterTools(AsyncWebRouter("auto")), f"{WORDS} {EARLY} end")
    shaped = await ok_on(tools, MCP_TOOL_EXTRACT, urls=[URL])
    offset = _offset(shaped)
    await _load(tools, isolated_home / ".env", **{ENV_TAVILY_API_KEY: EARLY})

    assert WORDS[:offset] + await _rest(tools, shaped["handle"], offset) == f"{WORDS} {VENDOR_MASK} end"


async def test_a_second_key_loaded_before_the_restart_never_moves_the_restart_later(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = _serve(monkeypatch, WebRouterTools(AsyncWebRouter("auto")), f"intro {EARLY} mid {LATE} {WORDS}")
    shaped = await ok_on(tools, MCP_TOOL_EXTRACT, urls=[URL])
    for name, key in ((ENV_TAVILY_API_KEY, EARLY), (ENV_BRAVE_API_KEY, LATE)):
        await _load(tools, isolated_home / ".env", **{name: key})
        failed, message = await outcome(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True, offset=200)
        assert failed and "offset 6:" in message


@pytest.mark.parametrize("text", ["false", 0])
async def test_a_text_that_is_no_boolean_is_refused(
    no_keys: None, monkeypatch: pytest.MonkeyPatch, text: object
) -> None:
    tools = _serve(monkeypatch, WebRouterTools(AsyncWebRouter("auto")), WORDS)
    shaped = await ok_on(tools, MCP_TOOL_EXTRACT, urls=[URL])
    failed, message = await outcome(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=text)
    assert failed and "'text' must be true or false" in message


@pytest.mark.parametrize("arguments", [{}, {"text": False}, {"text": None}], ids=["omitted", "false", "null"])
async def test_text_omitted_or_false_returns_the_raw_payload(
    no_keys: None, monkeypatch: pytest.MonkeyPatch, arguments: dict[str, Any]
) -> None:
    tools = _serve(monkeypatch, WebRouterTools(AsyncWebRouter("auto")), WORDS)
    shaped = await ok_on(tools, MCP_TOOL_EXTRACT, urls=[URL])
    assert (await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], **arguments))["raw"] == RAW


async def test_each_callers_text_pages_mask_their_own_key_and_their_handles_open_for_no_one_else(
    keyed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice, bob = (Principal(each.id, frozenset({MCP_TOOL_EXTRACT, MCP_TOOL_FETCH_RAW})) for each in (ALICE, BOB))
    callers = {alice.id: alice, bob.id: bob}
    pools = [
        PrincipalTools(lambda each: _serve(monkeypatch, factory(each), f"{KEY[each.id]} {WORDS}")) for _ in range(2)
    ]
    monkeypatch.setattr("tests.mcp.identity_helpers.CALLERS", {f"test-token-{name}": p for name, p in callers.items()})
    async with running(*(replica(pool) for pool in pools)) as (first, second):
        handles = {}
        for caller in (alice, bob):
            _, shaped = await call(first, caller, MCP_TOOL_EXTRACT, urls=[URL])
            handles[caller.id] = shaped["handle"]
            await call(second, caller, MCP_TOOL_EXTRACT, urls=[URL])
            offset = _offset(shaped)
            _, start = await call(first, caller, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True)
            failed, page = await call(
                first, caller, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True, offset=offset
            )
            assert not failed, page
            assert start["page"].startswith(f"{VENDOR_MASK} w0 ")
            assert f"{VENDOR_MASK} {WORDS}"[offset:].startswith(page["page"])

        assert handles[alice.id] != handles[bob.id]
        refused = [
            await call(first, bob, MCP_TOOL_FETCH_RAW, handle=handles[alice.id], text=True),
            await call(second, alice, MCP_TOOL_FETCH_RAW, handle=handles[alice.id], text=True),
        ]
    assert all(failed and "Unknown handle" in text for failed, text in refused)


async def test_a_caller_without_fetch_raw_cannot_page_text(no_keys: None, monkeypatch: pytest.MonkeyPatch) -> None:
    tools = _serve(monkeypatch, WebRouterTools(AsyncWebRouter("auto")), WORDS)
    shaped = await ok_on(tools, MCP_TOOL_EXTRACT, urls=[URL])
    reader = Principal("reader", frozenset({MCP_TOOL_EXTRACT}))
    result = await call_tool(tools, MCP_TOOL_FETCH_RAW, {"handle": shaped["handle"], "text": True}, reader)
    assert result.is_error and "Unknown tool" in result.content[0].text  # type: ignore[union-attr]
