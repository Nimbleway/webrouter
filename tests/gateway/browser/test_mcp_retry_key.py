"""A retry key on a browser tool: refused where a repeat would run twice, ignored where a session has to end."""

from __future__ import annotations

from typing import Any

import pytest
from tests.gateway.browser.conftest import Client, Stand, opened
from tests.gateway.mcp.conftest import call, refused

from web_router.constants import MCP_BROWSER_TOOLS
from web_router.providers.base import AsyncBrowserHandle
from web_router_gateway.mcp.constants import MSG_BROWSER_RETRY_KEY


async def test_a_retry_key_is_refused_before_anything_runs_but_never_holds_up_a_close(
    gateway: Client, stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    clicked: list[Any] = []

    async def click(self: AsyncBrowserHandle, **asked: Any) -> None:
        clicked.append(asked)

    monkeypatch.setattr(AsyncBrowserHandle, "click", click)
    async with gateway() as client:
        answers = [
            await call(client, tool, {}, idempotency_key=7) for tool in MCP_BROWSER_TOOLS if tool != "browser_close"
        ]
        assert not stand.steel.opens
        session = {"session_id": await opened(client)}
        answers.append(await call(client, "browser_click", {**session, "ref": "e1"}, idempotency_key="k"))
        closed = await call(client, "browser_close", session, idempotency_key="k")
    for answer in answers:
        assert refused(answer, "invalid_request")["message"] == MSG_BROWSER_RETRY_KEY
    assert not clicked
    assert closed["structuredContent"]["state"] == "closed" and not stand.steel.running
