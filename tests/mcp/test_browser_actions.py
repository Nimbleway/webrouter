"""The browser actions over a session table, a store and an argument reader of the caller's own."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from tests.mcp.test_browser_secret_retention import _Handle
from web_router.constants import (
    ENV_MCP_BROWSER_ALLOW_FILE_URLS,
    MCP_TOOL_BROWSER_CLOSE,
    MCP_TOOL_BROWSER_GOTO,
)
from web_router.mcp.browser_actions import BrowserActions
from web_router.mcp.browsers import BrowserSessions, BrowserToolError
from web_router.mcp.handles import HandleStore
from web_router.mcp.navigation import NavigationPolicy
from web_router.types_page import PageState


class _Browser(_Handle):
    def __init__(self) -> None:
        super().__init__(0)
        self.visited: list[str] = []

    async def goto(self, url: str) -> PageState:
        self.visited.append(url)
        return PageState(url=url, title=f"Served by {self.session_id}")


def _given(tool: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    return dict(arguments)


def _actions(sessions: BrowserSessions) -> BrowserActions:
    return BrowserActions(sessions, HandleStore().add, _given)


async def _open(sessions: BrowserSessions) -> tuple[str, _Browser]:
    browser = _Browser()

    async def opener() -> Any:
        return browser

    return await sessions.open(opener), browser


async def test_the_actions_run_on_the_callers_own_sessions() -> None:
    sessions = BrowserSessions()
    handlers = _actions(sessions).handlers()
    session_id, browser = await _open(sessions)

    state = await handlers[MCP_TOOL_BROWSER_GOTO]({"session_id": session_id, "url": "https://example.com/"})
    closed = await handlers[MCP_TOOL_BROWSER_CLOSE]({"session_id": session_id})

    assert isinstance(state, dict)
    assert (state["session_id"], state["url"]) == (session_id, "https://example.com/")
    assert browser.session_id not in str(state)
    assert closed == {"session_id": session_id, "state": "released"}
    assert len(sessions) == 0


async def test_the_callers_policy_replaces_the_environments(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_BROWSER_ALLOW_FILE_URLS, "1")
    given: list[str] = []

    def policy(cdp_url: str) -> NavigationPolicy:
        given.append(cdp_url)
        return NavigationPolicy(allow_files=False)

    sessions = BrowserSessions(policy=policy)
    session_id, browser = await _open(sessions)

    with pytest.raises(BrowserToolError, match="refused"):
        await _actions(sessions).handlers()[MCP_TOOL_BROWSER_GOTO](
            {"session_id": session_id, "url": "file:///etc/hosts"}
        )

    assert given == [browser.cdp_url]
    assert browser.visited == []
