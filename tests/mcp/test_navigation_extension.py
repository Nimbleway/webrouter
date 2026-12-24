"""The navigation guard and a CAPTCHA solver's extension, whose own scripts have to reach the page."""

from __future__ import annotations

import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from tests.mcp.test_navigation import FakeRequest, FakeRoute, _installed
from tests.providers.captcha_extension_helpers import KEY, extension, no_solver_environment
from tests.providers.test_local_captcha_browser import CHROMIUM, _Page
from web_router.constants import MCP_BROWSER_ROUTE_ABORT
from web_router.mcp.navigation import NavigationGuard, NavigationPolicy
from web_router.providers import _local_captcha
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

__all__ = ["extension", "no_solver_environment"]

ADDS_A_SCRIPT = """
const added = document.createElement("script");
added.type = "module";
added.src = chrome.runtime.getURL("assets/config.js");
added.onload = () => { document.documentElement.dataset.added = "loaded"; };
added.onerror = () => { document.documentElement.dataset.added = "blocked"; };
document.documentElement.append(added);
"""


async def test_an_extensions_own_file_is_let_through_and_its_page_is_not() -> None:
    guard, page = await _installed()
    script = FakeRoute(FakeRequest("chrome-extension://abcdef/dom.js", navigation=False))
    opened = FakeRoute(FakeRequest("chrome-extension://abcdef/popup.html"))

    await page.context.routes["http"](script)
    assert script.outcome == ("continue", None)
    assert await guard.settle() is None

    await page.context.routes["http"](opened)
    assert opened.outcome == ("abort", MCP_BROWSER_ROUTE_ABORT)
    assert "chrome-extension" in (await guard.settle() or "")


@pytest.mark.parametrize(
    "url", ["file:///etc/hosts", "chrome://settings/a.js", "devtools://devtools/a.js", "http://[bad/a.js"]
)
async def test_any_other_refused_file_is_still_aborted(url: str) -> None:
    _, page = await _installed()
    route = FakeRoute(FakeRequest(url, navigation=False))

    await page.context.routes["http"](route)

    assert route.outcome == ("abort", MCP_BROWSER_ROUTE_ABORT)


@pytest.mark.browser
@pytest.mark.skipif(CHROMIUM is None, reason="no Chromium is installed")
@pytest.mark.skipif(sys.platform == "win32", reason="solving is refused on Windows")
@pytest.mark.usefixtures("no_solver_environment")
async def test_the_solvers_extension_reaches_a_guarded_page(extension: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from playwright.async_api import async_playwright

    monkeypatch.setattr(_local_captcha, "check_key", lambda solver: None)
    (extension / "page.js").write_text(ADDS_A_SCRIPT)
    solver = {"api_key": KEY, "sites": ["named.test"], "extension_path": extension}
    provider = LocalBrowserProvider(executable_path=CHROMIUM, captcha_solver=solver)
    options: dict[str, Any] = {"host-resolver-rules": "MAP *.test 127.0.0.1"}
    if sys.platform == "darwin":
        options["use-mock-keychain"] = True  # Otherwise macOS can ask for the login password, and the page waits.
    with ThreadingHTTPServer(("127.0.0.1", 0), _Page) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with provider.open(BrowserRequest(solve_captchas=True, provider_options=options)) as browser:
            async with async_playwright() as playwright:
                connected = await playwright.chromium.connect_over_cdp(browser.cdp_url)
                page = await connected.contexts[0].new_page()
                guard = NavigationGuard(NavigationPolicy.for_session(browser.cdp_url))
                await guard.install(page)
                await page.goto(f"http://named.test:{server.server_port}/")
                added = await page.wait_for_function("document.documentElement.dataset.added", timeout=10_000)
                assert await added.json_value() == "loaded"
                assert await guard.settle() is None
        server.shutdown()
