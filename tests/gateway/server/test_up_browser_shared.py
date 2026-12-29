"""One key's browser through a real ``up``: a page of 20 MB, a client that hung up on its open, and odd timeouts."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
import pytest

from tests.gateway.mcp.conftest import call
from tests.gateway.server.test_up_browser import Up, pytestmark, up
from web_router.constants_mcp_browser import MCP_MSG_BROWSER_READ_CUT

__all__ = ["pytestmark", "up"]

LONGEST_WAIT = 0.75
"""Seconds. Without the limit on a page's text, the read alone holds every other caller up for longer than this."""


def _client(up: Up, *, wait: float = 60) -> httpx.AsyncClient:
    address = f"http://127.0.0.1:{up.env['WEB_ROUTER_GATEWAY_PORT']}"
    return httpx.AsyncClient(base_url=address, headers={"Authorization": f"Bearer {up.token}"}, timeout=wait)


async def test_a_large_page_does_not_hold_up_other_callers(up: Up) -> None:
    waits: list[float] = []
    was_read = asyncio.Event()

    async def others(client: httpx.AsyncClient) -> None:
        while not was_read.is_set():
            asked = time.perf_counter()
            await client.get("/healthz")
            waits.append(time.perf_counter() - asked)
            await asyncio.sleep(0.02)

    async with _client(up) as client:
        session = (await call(client, "browser_open", {}))["structuredContent"]["session_id"]
        await call(client, "browser_goto", {"session_id": session, "url": f"{up.steel.url}/pages/large.html"})
        async with asyncio.TaskGroup() as group:  # waits for the poll still under way at the read's end: it counts too
            group.create_task(others(client))
            read = await call(client, "browser_read", {"session_id": session})
            was_read.set()
        await call(client, "browser_close", {"session_id": session})
    assert MCP_MSG_BROWSER_READ_CUT in read["structuredContent"]["note"]
    assert max(waits) < LONGEST_WAIT


async def test_a_client_that_hung_up_on_its_open_is_told_which_session_to_close(
    up: Up, monkeypatch: pytest.MonkeyPatch
) -> None:
    open_browser = up.steel.router.open_browser

    def slow(*arguments: Any) -> Any:
        time.sleep(1)
        return open_browser(*arguments)

    monkeypatch.setattr(up.steel.router, "open_browser", slow)
    async with _client(up) as client:
        async with _client(up, wait=0.5) as hurried:
            with pytest.raises(httpx.TimeoutException):
                await call(hurried, "browser_open", {})
        for _ in range(100):
            refused = (await call(client, "browser_open", {}))["content"][0]["text"]
            if "still opening" not in refused:
                break
            await asyncio.sleep(0.1)
        session = next(word for word in refused.replace(";", " ").split() if word.startswith("browser-"))
        assert up.steel.running
        closed = await call(client, "browser_close", {"session_id": session})
    assert closed["structuredContent"]["state"] == "closed" and not up.steel.running


async def test_a_timeout_that_is_no_positive_number_is_refused_and_the_session_goes_on(up: Up) -> None:
    page = f"{up.steel.url}/pages/form.html"
    async with _client(up) as client:
        session = (await call(client, "browser_open", {}))["structuredContent"]["session_id"]
        for timeout in (float("nan"), -1):
            answer = await call(client, "browser_goto", {"session_id": session, "url": page, "timeout": timeout})
            assert answer["isError"] and "invalid_request" in answer["content"][0]["text"]
        went = await call(client, "browser_goto", {"session_id": session, "url": page})
        await call(client, "browser_close", {"session_id": session})
    assert went["structuredContent"]["url"] == page
