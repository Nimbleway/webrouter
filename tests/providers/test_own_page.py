"""Which page a handle drives: the browser's first one, unless the backend starts with one that cannot be driven.

Lightpanda lists a placeholder page that answers no navigation, so its handles open a page of their own; every other
backend's first page carries its profile and is reused. A fake Playwright stands in, as in test_browser_actions.py.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import pytest

from web_router.constants import PROVIDER_LOCAL, PROVIDER_STEEL
from web_router.constants_lightpanda import PROVIDER_LIGHTPANDA
from web_router.providers import _page
from web_router.providers._own_page import adopted_page


class _Page:
    def __init__(self, name: str, visited: list[str]) -> None:
        self.name, self.visited, self.url = name, visited, "about:blank"

    def goto(self, url: str, **_: Any) -> Any:
        self.visited.append(self.name)
        self.url = url
        return SimpleNamespace(status=200)

    def title(self) -> str:
        return self.name

    def on(self, *_: Any) -> None:
        pass

    def is_closed(self) -> bool:
        return False


class _AsyncPage(_Page):
    async def goto(self, url: str, **_: Any) -> Any:  # type: ignore[override]
        return _Page.goto(self, url)

    async def title(self) -> str:  # type: ignore[override]
        return self.name


def _browser(page_cls: type[_Page], visited: list[str], *, is_async: bool) -> Any:
    first = page_cls("first", visited)

    def new_page() -> _Page:
        return page_cls("new", visited)

    async def anew_page() -> _Page:
        return new_page()

    context = SimpleNamespace(pages=[first], new_page=anew_page if is_async else new_page)
    return SimpleNamespace(contexts=[context], close=lambda: None, is_connected=lambda: True)


@pytest.fixture
def visited(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Which page each goto landed on, through a fake Playwright for both APIs."""
    pages: list[str] = []

    def connect(url: str, timeout: float) -> Any:
        return _browser(_Page, pages, is_async=False)

    async def aconnect(url: str, timeout: float) -> Any:
        return _browser(_AsyncPage, pages, is_async=True)

    async def astart() -> Any:
        async def stop() -> None:
            pass

        return SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=aconnect), stop=stop)

    sync_playwright = SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=connect), stop=lambda: None)
    monkeypatch.setattr(_page, "_THREAD", threading.local())
    monkeypatch.setattr(_page, "_sync_api", lambda: lambda: SimpleNamespace(start=lambda: sync_playwright))
    monkeypatch.setattr(_page, "_async_api", lambda: lambda: SimpleNamespace(start=astart))
    return pages


@pytest.mark.parametrize(
    ("provider", "expected"), [(PROVIDER_LIGHTPANDA, "new"), (PROVIDER_LOCAL, "first"), (PROVIDER_STEEL, "first")]
)
def test_the_sync_handle_opens_its_own_page_only_where_the_first_cannot_be_driven(
    visited: list[str], provider: str, expected: str
) -> None:
    _page.SyncPage(provider, "s1", "ws://127.0.0.1:1/").goto("https://example.com/", wait_until=None, timeout=None)
    assert visited == [expected]


@pytest.mark.parametrize(("provider", "expected"), [(PROVIDER_LIGHTPANDA, "new"), (PROVIDER_LOCAL, "first")])
async def test_the_async_handle_picks_the_same_page(visited: list[str], provider: str, expected: str) -> None:
    page = _page.AsyncPage(provider, "s1", "ws://127.0.0.1:1/")
    await page.goto("https://example.com/", wait_until=None, timeout=None)
    assert visited == [expected]


def test_a_context_with_no_page_yet_gets_a_new_one_whatever_the_backend() -> None:
    assert adopted_page(PROVIDER_LOCAL, []) is None
    assert adopted_page(PROVIDER_LOCAL, ["first", "second"]) == "first"
