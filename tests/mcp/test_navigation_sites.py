"""A policy with ``sites``: a page opens on them alone, while what a page loads may come from anywhere."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from unittest.mock import AsyncMock

import pytest

from tests.mcp.test_navigation import FakePlaywrightPage, FakeRequest, FakeRoute, FakeSocket
from tests.providers.captcha_extension_helpers import TEST_SITES_HERE
from tests.providers.test_local_captcha_browser import CHROMIUM
from web_router.constants import MCP_BROWSER_ROUTE_ABORT
from web_router.mcp.navigation import NavigationGuard, NavigationPolicy
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

POLICY = NavigationPolicy(sites=("example.com", "xn--bcher-kva.example"))


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/",
        "https://EXAMPLE.com.:8443/a?b",
        "http://www.example.com/",
        "https://xn--bcher-kva.example/",
        "about:blank",
    ],
)
def test_a_page_opens_on_a_named_site_and_its_subdomains(url: str) -> None:
    assert POLICY.refusal(url) is None


@pytest.mark.parametrize("url", ["https://badexample.com/", "https://example.com.evil.test/", "http://192.0.2.1/"])
def test_a_page_anywhere_else_is_refused_naming_the_sites(url: str) -> None:
    assert "example.com, xn--bcher-kva.example" in (POLICY.refusal(url) or "")
    assert NavigationPolicy().refusal(url) is None


def test_a_named_site_opens_no_address_that_is_refused_anyway() -> None:
    policy = NavigationPolicy(sites=("google.internal",))
    assert "metadata" in (policy.refusal("http://metadata.google.internal/") or "")


async def test_a_script_a_frame_and_a_socket_of_another_site_pass_and_its_page_is_never_requested() -> None:
    guard, page = NavigationGuard(POLICY), FakePlaywrightPage()
    await guard.install(page)  # type: ignore[arg-type]
    page.context.pages = [page]  # type: ignore[attr-defined]
    script = FakeRoute(FakeRequest("https://192.0.2.1/captcha.js", navigation=False))
    frame = FakeRoute(FakeRequest("https://192.0.2.1/captcha", main_frame=False))
    opened, socket = FakeRoute(FakeRequest("https://192.0.2.1/")), FakeSocket("wss://192.0.2.1/")

    for part in (script, frame):
        await page.context.routes["http"](part)
        page.context.listeners["request"](part.request)
        assert part.outcome == ("continue", None)
    await page.context.routes["ws"](socket)
    assert socket.outcome == "connected"
    assert await guard.settle() is None

    await page.context.routes["http"](opened)
    assert opened.outcome == ("abort", MCP_BROWSER_ROUTE_ABORT)
    assert "only on example.com" in (await guard.settle() or "")


class _Tab:
    """A tab beside the session's own: ``closing`` is what its close does."""

    def __init__(self, url: str, closing: Any = AsyncMock()) -> None:
        self.url, self.closing, self.closed = url, closing, False

    async def close(self) -> None:
        await self.closing()
        self.closed = True


async def _refused_with(guard: NavigationGuard, *tabs: _Tab) -> tuple[FakePlaywrightPage, str | None]:
    page = FakePlaywrightPage()
    await guard.install(page)  # type: ignore[arg-type]
    page.context.pages = [page, *tabs]  # type: ignore[attr-defined]
    page.url = "http://169.254.169.254/"
    return page, await guard.settle()


async def test_a_refused_page_takes_the_other_tabs_with_it_and_one_that_stays_open_stops_nothing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("web_router.mcp.navigation_rules.BROWSER_ACTION_TIMEOUT", 0.05)
    broken = _Tab("https://example.com/", AsyncMock(side_effect=RuntimeError("https://x/")))
    hung, together = _Tab("about:blank", asyncio.Event().wait), asyncio.Barrier(2)
    pair = _Tab("", together.wait), _Tab("", together.wait)  # neither closes before the other tries to
    page, reason = await _refused_with(NavigationGuard(POLICY), broken, hung, *pair)

    assert reason and page.url == "about:blank" and all(tab.closed for tab in pair)
    assert [record.args for record in caplog.records] == [("RuntimeError",), ("TimeoutError",)]


async def test_a_policy_without_sites_leaves_the_other_tabs_open() -> None:
    tab = _Tab("https://192.0.2.1/")
    page, reason = await _refused_with(NavigationGuard(NavigationPolicy()), tab)

    assert reason and not tab.closed and "page" not in page.context.listeners


@pytest.mark.parametrize(
    ("url", "closed"),
    [("https://192.0.2.1/", True), ("https://example.com/", False), ("chrome-error://chromewebdata/", False)],
)
async def test_a_tab_listed_after_its_action_is_closed_on_another_site(url: str, closed: bool) -> None:
    page, tab = FakePlaywrightPage(), _Tab(url)
    await NavigationGuard(POLICY).install(page)  # type: ignore[arg-type]

    await page.context.listeners["page"](tab)

    assert tab.closed is closed


class _Site(BaseHTTPRequestHandler):
    """``/frame`` embeds another site's page, ``/link`` links to it, ``/away`` redirects to it, ``/popup`` opens it.

    ``/slow`` opens it in a tab whose answer takes a second.
    """

    def do_GET(self) -> None:
        if self.path == "/late":
            time.sleep(1)
        other = f"http://other.test:{self.server.server_address[1]}/inner"
        self.send_response(302 if self.path in ("/away", "/late") else 200)
        self.send_header("location", other)
        self.send_header("content-type", "text/html")
        self.end_headers()
        pages = {
            "/frame": f'<iframe src="{other}"></iframe>',
            "/link": f'<a href="{other}">go</a>',
            "/popup": '<a href="/away" target="_blank">go</a>',
            "/slow": '<a href="/late" target="_blank">go</a>',
        }
        self.wfile.write(pages.get(self.path, "inner").encode())

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def port() -> Iterator[int]:
    with ThreadingHTTPServer(("127.0.0.1", 0), _Site) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server.server_port
        server.shutdown()


@pytest.mark.browser
@pytest.mark.skipif(CHROMIUM is None, reason="no Chromium is installed")
async def test_a_real_browser_loads_another_sites_frame_but_not_its_page(port: int) -> None:
    from playwright.async_api import async_playwright

    provider = LocalBrowserProvider(executable_path=CHROMIUM)
    with provider.open(BrowserRequest(provider_options=TEST_SITES_HERE)) as browser:
        async with async_playwright() as playwright:
            connected = await playwright.chromium.connect_over_cdp(browser.cdp_url)
            page = await connected.contexts[0].new_page()
            guard = NavigationGuard(NavigationPolicy(sites=("named.test",)))
            await guard.install(page)

            await page.goto(f"http://named.test:{port}/frame")
            assert await page.frames[1].locator("body").inner_text() == "inner"
            assert await guard.settle() is None

            await page.goto(f"http://named.test:{port}/link")
            await page.locator("a").click()
            assert "only on named.test" in (await guard.settle() or "")
            assert page.url == "about:blank"

            await page.goto(f"http://named.test:{port}/away")
            assert "only on named.test" in (await guard.settle() or "")
            assert page.url == "about:blank"

            await page.goto(f"http://named.test:{port}/popup")
            async with page.context.expect_page() as opened:
                await page.locator("a").click()
            await (await opened.value).wait_for_url("**/inner")
            assert "only on named.test" in (await guard.settle() or "")
            assert page.context.pages == [page]

            await page.goto(f"http://named.test:{port}/slow")
            async with page.context.expect_page() as opened:
                await page.locator("a").click()
                assert await guard.settle() is None  # the tab has no answer yet, so nothing is known of it
            await (await opened.value).wait_for_event("close")
            assert page.context.pages == [page]
