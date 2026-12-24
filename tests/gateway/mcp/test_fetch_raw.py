"""``fetch_raw`` is bounded like the other tools: the key's limits, a page at a time, off the event loop."""

from __future__ import annotations

import json
import threading
from typing import Any

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.fixtures.fake_provider.providers import FakeExtract
from tests.gateway.api.conftest import Rig, config
from tests.gateway.mcp.conftest import call, refused
from web_router import ExtractResponse
from web_router.types import ExtractedDocument, ExtractRequest
from web_router_gateway.mcp import tools

RAW = [{"line": f"row {n}: " + "text " * 20} for n in range(100)]
"""A payload many pages long at 100 characters a page."""


@pytest.fixture(autouse=True)
def long_raw(monkeypatch: pytest.MonkeyPatch) -> None:
    async def extracted(self: FakeExtract, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        return ExtractResponse(provider="vendor-a", documents=[ExtractedDocument(url=urls[0], content="page")], raw=RAW)

    monkeypatch.setattr(FakeExtract, "_aextract", extracted)


async def _handle(client: httpx.AsyncClient) -> str:
    result = await call(client, "extract", {"urls": ["https://docs.example/a"], "provider": "vendor-a"})
    assert result["isError"] is False, result
    handle: str = result["structuredContent"]["handle"]
    return handle


@pytest.mark.parametrize("limits", [{"key": {"rpm": 1}}, {}])
async def test_a_read_counts_toward_the_key_rate(rig: Rig, vendor: FakeVendor, limits: dict[str, Any]) -> None:
    async with rig.client(rig.app(config(limits=limits))) as client:
        read = await call(client, "fetch_raw", {"handle": await _handle(client)})
    if limits:
        assert refused(read, "rate_limited")["details"]["retry_after"] >= 1
    else:
        assert read["isError"] is False and read["structuredContent"]["page"], read


async def test_pages_of_a_size_asked_add_up_to_the_whole_payload(rig: Rig, vendor: FakeVendor) -> None:
    pages, offset = [], 0
    async with rig.client(rig.app()) as client:
        handle = await _handle(client)
        while offset is not None:
            read = await call(client, "fetch_raw", {"handle": handle, "offset": offset, "max_chars": 100})
            page = read["structuredContent"]
            assert len(json.dumps(page["page"])) - 2 <= 100, page  # as sent, inside a JSON string
            pages.append(page["page"])
            offset = page.get("next_offset")
    assert len(pages) > 1 and json.loads("".join(pages)) == RAW


async def test_an_unpaged_read_is_one_page_of_the_default_size(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app()) as client:
        page = (await call(client, "fetch_raw", {"handle": await _handle(client)}))["structuredContent"]
    assert page["offset"] == 0 and page["next_offset"] <= tools.max_response_chars() < page["total_chars"]


async def test_a_default_page_stays_within_the_cap(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WEB_ROUTER_MCP_MAX_CHARS", "10000000")
    monkeypatch.setattr(tools.m, "MAX_PAGE_CHARS", 100)
    async with rig.client(rig.app()) as client:
        page = (await call(client, "fetch_raw", {"handle": await _handle(client)}))["structuredContent"]
    assert page["next_offset"] <= 100 < page["total_chars"], page


@pytest.mark.parametrize(
    "extra",
    [{"max_chars": 5}, {"max_chars": tools.m.MAX_PAGE_CHARS + 1}, {"offset": -1}, {"offset": "0"}, {"format": "raw"}],
)
async def test_an_argument_the_tool_does_not_honor_is_refused(
    rig: Rig, vendor: FakeVendor, extra: dict[str, Any]
) -> None:
    async with rig.client(rig.app()) as client:
        read = await call(client, "fetch_raw", {"handle": await _handle(client), **extra})
    refused(read, "invalid_request")


async def test_an_offset_past_the_end_is_refused(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app()) as client:
        read = await call(client, "fetch_raw", {"handle": await _handle(client), "offset": 10**9})
    assert "past the end" in refused(read, "invalid_request")["message"]


async def test_a_page_is_cut_and_rendered_off_the_event_loop(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: list[threading.Thread] = []
    cut, render = tools._page, tools.render_masked

    def seen(work: Any) -> Any:
        def run(*args: Any) -> Any:
            threads.append(threading.current_thread())
            return work(*args)

        return run

    async with rig.client(rig.app()) as client:
        handle = await _handle(client)
        monkeypatch.setattr(tools, "_page", seen(cut))
        monkeypatch.setattr(tools, "render_masked", seen(render))
        await call(client, "fetch_raw", {"handle": handle})
    assert len(threads) == 3 and threading.main_thread() not in threads  # the page, its render, the result
