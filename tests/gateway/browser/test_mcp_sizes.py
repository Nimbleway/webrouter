"""What the browser tools answer for a page or an image too large to keep or to send."""

from __future__ import annotations

from typing import Any

import pytest
from tests.gateway.browser.conftest import Client, opened
from tests.gateway.mcp.conftest import call, refused

from web_router.providers.base import AsyncBrowserHandle
from web_router.types import ExtractedDocument
from web_router.types_page import Screenshot
from web_router_gateway.mcp.constants import MAX_RAW_BYTES, MSG_UNKEPT
from web_router_gateway.mcp.constants_browser import MAX_SCREENSHOT_BYTES, MSG_LARGE_SCREENSHOT

URL = "https://example.com/"


@pytest.mark.parametrize("too_large", [False, True])
async def test_a_cut_read_points_at_fetch_raw_only_when_the_page_was_kept(
    gateway: Client, monkeypatch: pytest.MonkeyPatch, too_large: bool
) -> None:
    content = "x" * (MAX_RAW_BYTES if too_large else MAX_RAW_BYTES // 2)

    async def read(self: AsyncBrowserHandle, **_: Any) -> ExtractedDocument:
        return ExtractedDocument(url=URL, content=content, format="text")

    monkeypatch.setattr(AsyncBrowserHandle, "read", read)
    async with gateway() as client:
        session = {"session_id": await opened(client)}
        answer = (await call(client, "browser_read", session))["structuredContent"]
        raw = await call(client, "fetch_raw", {"handle": answer["handle"]})
        await call(client, "browser_close", session)
    assert raw["isError"] is too_large
    assert ("fetch_raw with this handle" in answer["note"]) is not too_large
    assert (MSG_UNKEPT["size"].strip() in answer["note"]) is too_large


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
