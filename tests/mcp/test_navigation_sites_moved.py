"""A page that left its sites by itself, between two actions, is not acted on."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from tests.mcp.test_browser_secret_retention import _Handle
from tests.mcp.test_navigation import FakePlaywrightPage
from web_router.constants import MCP_BROWSER_BLANK_URL
from web_router.exceptions import PageClosedError
from web_router.mcp.browsers import BrowserSessions, BrowserToolError
from web_router.mcp.navigation import NavigationGuard, NavigationPolicy


class _Page(FakePlaywrightPage):
    """Like a real page, a closed one keeps the address it was on and cannot leave it."""

    closed = False

    def is_closed(self) -> bool:
        return self.closed

    async def goto(self, url: str, **kwargs: Any) -> None:
        if not self.closed:
            await super().goto(url, **kwargs)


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
    sessions, handle, page = BrowserSessions(policy=lambda _: policy), _Connecting(0), _Page()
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


async def test_a_page_lost_after_it_moved_still_ends_its_session() -> None:
    sessions = BrowserSessions(policy=lambda _: NavigationPolicy(sites=("example.com",)))
    handle, page = _Connecting(0), _Page()

    async def opener() -> Any:
        return handle

    async def act(_: object) -> None:
        raise PageClosedError("fake", "id", "type", "the page is gone")

    session_id = await sessions.open(opener)
    await handle.install(page)
    page.url, page.closed = "https://192.0.2.1/", True

    with pytest.raises(BrowserToolError, match="the page is gone"):
        await sessions.run(session_id, "browser_type", act)
    assert sessions._sessions == {}


async def test_what_a_page_read_off_its_sites_is_withheld_though_it_closed_meanwhile() -> None:
    sessions = BrowserSessions(policy=lambda _: NavigationPolicy(sites=("example.com",)))
    handle, page = _Connecting(0), _Page()

    async def opener() -> Any:
        return handle

    async def read(_: object) -> str:
        page.url, page.closed = "https://192.0.2.1/", True
        return "text of another site"

    session_id = await sessions.open(opener)
    await handle.install(page)
    page.context.pages = [page]  # type: ignore[attr-defined]

    with pytest.raises(BrowserToolError, match="browser_read refused"):
        await sessions.run(session_id, "browser_read", read)


async def test_a_page_that_cannot_be_sent_back_is_refused_and_logged_without_its_address(
    caplog: pytest.LogCaptureFixture,
) -> None:
    guard, page = NavigationGuard(NavigationPolicy()), FakePlaywrightPage()
    await guard.install(page)  # type: ignore[arg-type]
    page.url = "http://169.254.169.254/"
    page.goto = AsyncMock(side_effect=RuntimeError("http://169.254.169.254/"))  # type: ignore[method-assign]

    assert "metadata" in (await guard.settle() or "")
    assert [(record.levelname, record.args) for record in caplog.records] == [("WARNING", ("RuntimeError",))]
    assert "169.254" not in caplog.text  # no traceback either, which would print the address
