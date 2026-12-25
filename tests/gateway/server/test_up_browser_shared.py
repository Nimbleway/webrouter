"""One key's browser through a real ``up``, seen by others: a page of 20 MB, and a client that hung up on its open."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
import pytest

from tests.gateway.server.test_up_browser import Up, pytestmark, up
from web_router.constants_mcp_env import MCP_MSG_BROWSER_READ_CUT

__all__ = ["pytestmark", "up"]

LONGEST_WAIT = 0.75
"""Seconds. Without the limit on a page's text, the read alone holds every other caller up for longer than this."""


async def _call(up: Up, client: httpx.AsyncClient, tool: str, *, timeout: float = 60, **arguments: Any) -> Any:
    answer = await client.post(
        f"http://127.0.0.1:{up.env['WEB_ROUTER_GATEWAY_PORT']}/mcp",
        headers={"Authorization": f"Bearer {up.token}", "Accept": "application/json, text/event-stream"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}},
        timeout=timeout,
    )
    return answer.json()["result"]


async def test_a_large_page_does_not_hold_up_other_callers(up: Up) -> None:
    waits: list[float] = []

    async def others(client: httpx.AsyncClient) -> None:
        while True:
            asked = time.perf_counter()
            await client.get(f"http://127.0.0.1:{up.env['WEB_ROUTER_GATEWAY_PORT']}/healthz", timeout=60)
            waits.append(time.perf_counter() - asked)
            await asyncio.sleep(0.02)

    async with httpx.AsyncClient() as client:
        session = (await _call(up, client, "browser_open"))["structuredContent"]["session_id"]
        await _call(up, client, "browser_goto", session_id=session, url=f"{up.steel.url}/pages/large.html")
        polling = asyncio.create_task(others(client))
        read = await _call(up, client, "browser_read", session_id=session)
        tree = await _call(up, client, "browser_snapshot", session_id=session)
        polling.cancel()
        await _call(up, client, "browser_close", session_id=session)
    assert MCP_MSG_BROWSER_READ_CUT in read["structuredContent"]["note"]
    assert not tree["isError"]
    assert max(waits) < LONGEST_WAIT


async def test_a_client_that_hung_up_on_its_open_is_told_which_session_to_close(
    up: Up, monkeypatch: pytest.MonkeyPatch
) -> None:
    open_browser = up.steel.router.open_browser

    def slow(*arguments: Any) -> Any:
        time.sleep(1)
        return open_browser(*arguments)

    monkeypatch.setattr(up.steel.router, "open_browser", slow)
    async with httpx.AsyncClient() as client:
        with pytest.raises(httpx.TimeoutException):
            await _call(up, client, "browser_open", timeout=0.5)
        for _ in range(100):
            refused = (await _call(up, client, "browser_open"))["content"][0]["text"]
            if "still opening" not in refused:
                break
            await asyncio.sleep(0.1)
        session = next(word for word in refused.replace(";", " ").split() if word.startswith("browser-"))
        assert up.steel.running
        closed = await _call(up, client, "browser_close", session_id=session)
    assert closed["structuredContent"]["state"] == "closed" and not up.steel.running
