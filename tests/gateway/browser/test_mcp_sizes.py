"""What the browser tools do with a page or an image too large to search or to send, and where a page is kept."""

from __future__ import annotations

import contextlib
import threading
from typing import Any

import httpx
import pytest
from tests.gateway.browser.conftest import SECRET, Client, Stand, app_of, opened
from tests.gateway.execution.conftest import SET
from tests.gateway.isolation.gateway_adapter import GatewayPool
from tests.gateway.mcp.conftest import call, refused

from web_router import AsyncWebRouter
from web_router.constants_mcp_browser import MCP_MSG_BROWSER_READ_CUT
from web_router.constants_mcp_raw import MCP_MSG_RAW_HINT, MCP_MSG_RAW_HINT_MORE
from web_router.providers.base import AsyncBrowserHandle
from web_router.providers.nimble import NimbleProvider
from web_router.types import ExtractedDocument, SearchRequest, SearchResponse
from web_router.types_page import Screenshot
from web_router_gateway.browser.constants import MAX_PAGE_TEXT
from web_router_gateway.execution import Grant
from web_router_gateway.mcp import browser
from web_router_gateway.mcp import constants as m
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
        page: dict[str, Any] = {"next_offset": 0}
        while "next_offset" in page:  # as the note says: with the handle, page after page
            following = {"handle": answer["handle"], "offset": page["next_offset"]}
            page = (await call(client, "fetch_raw", following))["structuredContent"]
        await call(client, "browser_close", session)
    assert page["offset"] and page["page"].endswith("}"), "the last page ends the payload"
    assert (MCP_MSG_RAW_HINT_MORE if over else MCP_MSG_RAW_HINT) in answer["note"]
    assert "text=true" not in answer["note"], "the Gateway's fetch_raw takes no text"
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


@pytest.mark.parametrize(("limit", "one_page"), [("PAGE_RECORDS", 1), ("PAGE_RAW_BYTES", 3000)])
async def test_page_reads_have_a_store_of_their_own_and_push_out_no_paid_result(
    gateway: Client, stand: Stand, monkeypatch: pytest.MonkeyPatch, limit: str, one_page: int
) -> None:
    async def read(self: AsyncBrowserHandle, **_: Any) -> ExtractedDocument:
        return ExtractedDocument(url=URL, content="Hello" * 400, format="text")

    async def search(self: NimbleProvider, request: SearchRequest) -> SearchResponse:
        return SearchResponse(provider="nimble", query=request.query, raw={"paid": True})

    def router(_: Any) -> AsyncWebRouter:
        steel = {"api_key": SECRET, "transport": httpx.MockTransport(stand.steel)}
        return AsyncWebRouter(provider_config={"steel": steel, "nimble": {"api_key": "k"}}, use_environment=False)

    monkeypatch.setattr(AsyncBrowserHandle, "read", read)
    monkeypatch.setattr(NimbleProvider, "_asearch", search)
    monkeypatch.setattr(m, limit, one_page)
    # The named vendors only: a keyless one would search the real web.
    grant = Grant(SET, methods=frozenset({"browser", "search"}), providers=frozenset({"steel", "nimble"}))
    with contextlib.closing(GatewayPool({SET: {"steel": SECRET, "nimble": "k"}}, router).pool) as pool:
        stand.rig.pool = pool
        app = app_of(stand, grant)
        async with gateway(app) as client, gateway(app) as other:
            session = {"session_id": await opened(client)}
            made = [await call(client, "search", {"query": "q"})]
            made += [await call(client, "browser_read", session) for _ in range(2)]
            handles = [{"handle": one["structuredContent"]["handle"]} for one in made]
            paid, first, last = [await call(client, "fetch_raw", handle) for handle in handles]
            theirs = await call(other, "fetch_raw", handles[-1])
            await call(client, "browser_close", session)
    assert "paid" in paid["structuredContent"]["page"] and "Hello" in last["structuredContent"]["page"]
    for gone in (first, theirs):  # over the limit, and another key's
        assert "Unknown handle" in refused(gone, "invalid_request")["message"]
