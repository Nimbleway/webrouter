"""What the browser tools answer for a page or an image too large to search or to send."""

from __future__ import annotations

import threading
from typing import Any

import pytest
from tests.gateway.browser.conftest import Client, opened
from tests.gateway.mcp.conftest import call, refused

from web_router.constants_mcp_browser import MCP_MSG_BROWSER_READ_CUT
from web_router.providers.base import AsyncBrowserHandle
from web_router.types import ExtractedDocument
from web_router.types_page import Screenshot
from web_router_gateway.browser.constants import MAX_PAGE_TEXT
from web_router_gateway.mcp import browser
from web_router_gateway.mcp.constants_browser import MAX_SCREENSHOT_BYTES, MSG_LARGE_SCREENSHOT

URL = "https://example.com/"


@pytest.mark.parametrize("over", [0, 1])
async def test_a_page_over_the_text_limit_is_cut_and_the_answer_says_so(
    gateway: Client, monkeypatch: pytest.MonkeyPatch, over: int
) -> None:
    content = "\U0001f600" * (MAX_PAGE_TEXT - len(URL) + over)  # the text that takes the most bytes to keep

    async def read(self: AsyncBrowserHandle, **_: Any) -> ExtractedDocument:
        return ExtractedDocument(url=URL, content=content, format="text")

    monkeypatch.setattr(AsyncBrowserHandle, "read", read)
    async with gateway() as client:
        session = {"session_id": await opened(client)}
        answer = (await call(client, "browser_read", session))["structuredContent"]
        raw = await call(client, "fetch_raw", {"handle": answer["handle"]})
        await call(client, "browser_close", session)
    assert raw["isError"] is False
    assert (MCP_MSG_BROWSER_READ_CUT in answer["note"]) is bool(over)


@pytest.mark.parametrize("over", [0, 1])
async def test_a_screenshot_over_the_limit_is_refused_and_the_session_stays(
    gateway: Client, monkeypatch: pytest.MonkeyPatch, over: int
) -> None:
    async def screenshot(self: AsyncBrowserHandle, **_: Any) -> Screenshot:
        return Screenshot(png=b"x" * (MAX_SCREENSHOT_BYTES + over), width=1, height=1, url=URL)

    monkeypatch.setattr(AsyncBrowserHandle, "screenshot", screenshot)
    async with gateway() as client:
        session = {"session_id": await opened(client)}
        shot = await call(client, "browser_screenshot", {**session, "full_page": True})
        closed = await call(client, "browser_close", session)
    if over:
        assert refused(shot, "invalid_request")["message"] == MSG_LARGE_SCREENSHOT
    else:
        assert shot["isError"] is False
    assert closed["structuredContent"]["state"] == "closed"


async def test_an_answer_is_put_together_without_holding_up_other_callers(
    gateway: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, threads = browser.result, []

    def recorded(*given: Any) -> Any:
        threads.append(threading.get_ident())
        return result(*given)

    async def screenshot(self: AsyncBrowserHandle, **_: Any) -> Screenshot:
        return Screenshot(png=b"x", width=1, height=1, url=URL)

    monkeypatch.setattr(AsyncBrowserHandle, "screenshot", screenshot)
    async with gateway() as client:
        session = {"session_id": await opened(client)}
        monkeypatch.setattr(browser, "result", recorded)
        await call(client, "browser_screenshot", session)
        monkeypatch.undo()
        await call(client, "browser_close", session)
    assert threads and threading.get_ident() not in threads
