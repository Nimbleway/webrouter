"""A page that left its sites by itself, between two actions, is not acted on."""

from __future__ import annotations

from typing import Any

import pytest

from tests.mcp.test_browser_secret_retention import _Handle
from tests.mcp.test_navigation import FakePlaywrightPage
from web_router.constants import MCP_BROWSER_BLANK_URL
from web_router.mcp.browsers import BrowserSessions, BrowserToolError
from web_router.mcp.navigation import NavigationPolicy


class _Connecting(_Handle):
    def on_connect(self, install: Any) -> None:
        self.install = install


@pytest.mark.parametrize(
    ("policy", "url", "acted"),
    [
        (NavigationPolicy(sites=("example.com",)), "https://192.0.2.1/", 0),
        (NavigationPolicy(), "http://169.254.169.254/", 1),
    ],
)
async def test_only_a_policy_with_sites_looks_where_the_page_is_before_the_action(
    policy: NavigationPolicy, url: str, acted: int
) -> None:
    sessions, handle, page = BrowserSessions(policy=lambda _: policy), _Connecting(0), FakePlaywrightPage()
    actions: list[str] = []

    async def opener() -> Any:
        return handle

    async def act(_: object) -> None:
        actions.append(page.url)

    session_id = await sessions.open(opener)
    await handle.install(page)
    page.context.pages = [page]  # type: ignore[attr-defined]
    page.url = url

    with pytest.raises(BrowserToolError, match="browser_type refused"):
        await sessions.run(session_id, "browser_type", act)
    assert (len(actions), page.url) == (acted, MCP_BROWSER_BLANK_URL)
    await sessions.run(session_id, "browser_type", act)
    assert actions[acted:] == [MCP_BROWSER_BLANK_URL]
