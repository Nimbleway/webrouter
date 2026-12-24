"""``solve_captchas`` in a real Chromium, with a stand-in extension and no solver behind it."""

from __future__ import annotations

import copy
import json
import shutil
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from tests.providers.captcha_extension_helpers import KEY, MANIFEST, SITE, extension, no_solver_environment
from web_router.exceptions import ConfigurationError
from web_router.providers import _local_captcha
from web_router.providers._local_cdp import CdpConnection
from web_router.providers._local_find import find_chromium
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

__all__ = ["extension", "no_solver_environment"]

KEY_IN_USE = """(async () => {
  const text = await (await fetch(chrome.runtime.getURL("assets/config.js"))).text();
  return text.match(/apiKey: "(.*)"/)[1];
})()"""


def _chromium() -> str | None:
    try:
        return find_chromium()
    except ConfigurationError:
        return None


CHROMIUM = _chromium()

pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(CHROMIUM is None, reason="no Chromium is installed"),
    pytest.mark.skipif(sys.platform == "win32", reason="solving is refused on Windows"),
    pytest.mark.usefixtures("no_solver_environment"),
]


@pytest.fixture(autouse=True)
def _unchecked_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_local_captcha, "check_key", lambda solver: None)


def _in_extension(cdp_url: str, script: str) -> Any:
    """What ``script`` gives in the stand-in extension's own worker."""
    endpoint = urlsplit(cdp_url)
    assert endpoint.port is not None
    with CdpConnection(endpoint.port, endpoint.path) as cdp:
        for target in cdp.call("Target.getTargets")["targetInfos"]:
            if target["type"] == "service_worker":
                session = cdp.attach(target["targetId"])
                if cdp.evaluate("chrome.runtime.getManifest().version", session) == "1.17.2":
                    return cdp.evaluate(script, session)
    return None


@pytest.mark.parametrize("headless", [True, False])
def test_chromium_runs_the_staged_extension(headless: bool, extension: Path) -> None:
    provider = LocalBrowserProvider(
        executable_path=CHROMIUM, captcha_solver={"api_key": KEY, "sites": [SITE], "extension_path": extension}
    )
    with provider.open(BrowserRequest(solve_captchas=True, headless=headless)) as browser:
        assert browser.session.raw is not None
        assert browser.session.raw["captcha_solver"] == {"name": "capsolver", "extension_version": "1.17.2"}
        assert _in_extension(browser.cdp_url, KEY_IN_USE) == KEY


def test_a_running_chromium_survives_losing_the_extension_folder(extension: Path) -> None:
    provider = LocalBrowserProvider(
        executable_path=CHROMIUM, captcha_solver={"api_key": KEY, "sites": [SITE], "extension_path": extension}
    )
    with provider.open(BrowserRequest(solve_captchas=True)) as browser:
        assert browser.session.raw is not None
        shutil.rmtree(Path(browser.session.raw["user_data_dir"]).parent / "extensions")
        endpoint = urlsplit(browser.cdp_url)
        assert endpoint.port is not None
        with CdpConnection(endpoint.port, endpoint.path) as cdp:
            page = cdp.call("Target.createTarget", {"url": "data:text/html,<title>still here</title>"})["targetId"]
            assert cdp.evaluate("document.readyState && 1 + 1", cdp.attach(page)) == 2
        assert browser.status() == "running"


class _Page(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("content-type", "text/html")
        self.end_headers()
        self.wfile.write(b"<body>a page</body>")

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def port() -> Iterator[int]:
    """A web server that answers for every host name mapped to this machine."""
    with ThreadingHTTPServer(("127.0.0.1", 0), _Page) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server.server_port
        server.shutdown()


READ_KEY = """(async () => {
  const file = "chrome-extension://%s/assets/config.js";
  const text = await fetch(file).then((answer) => answer.text(), () => "blocked");
  return [document.documentElement.dataset.solver ?? "off", text.match(/apiKey: "(.*)"/)?.[1] ?? text];
})()"""


def _open_page(url: str, cdp: CdpConnection) -> str:
    """The session attached to a new page, once ``url`` has loaded in it."""
    session = cdp.attach(cdp.call("Target.createTarget", {"url": url})["targetId"])
    while cdp.evaluate("location.href + document.readyState", session) != f"{url}complete":
        time.sleep(0.05)  # The connection's own deadline ends this.
    return session


def _seen_by(url: str, cdp: CdpConnection, extension_id: str) -> Any:
    """Whether the extension's script runs on the page at ``url``, and what the page reads of the key."""
    return cdp.evaluate(READ_KEY % extension_id, _open_page(url, cdp))


def test_only_a_page_on_a_named_site_meets_the_extension_and_its_key(extension: Path, port: int) -> None:
    solver = {"api_key": KEY, "sites": ["named.test", "*.wild.test"], "extension_path": extension}
    provider = LocalBrowserProvider(executable_path=CHROMIUM, captcha_solver=solver)
    mapped = {"host-resolver-rules": "MAP *.test 127.0.0.1"}
    with provider.open(BrowserRequest(solve_captchas=True, provider_options=mapped)) as browser:
        extension_id = _in_extension(browser.cdp_url, "chrome.runtime.id")
        endpoint = urlsplit(browser.cdp_url)
        assert endpoint.port is not None
        with CdpConnection(endpoint.port, endpoint.path) as cdp:
            seen = {
                host: _seen_by(f"http://{host}:{port}/", cdp, extension_id)
                for host in ("other.test", "named.test", "sub.named.test", "wild.test", "sub.wild.test", "notwild.test")
            }
    met, not_met = ["on", KEY], ["off", "blocked"]
    assert seen == {
        "other.test": not_met,
        "named.test": met,
        "sub.named.test": not_met,
        "wild.test": met,
        "sub.wild.test": met,
        "notwild.test": not_met,
    }


BILLING_WORKER = """globalThis.billed = [];
chrome.runtime.onMessage.addListener((message, sender) => { billed.push(sender.url); });
"""


def test_only_a_named_site_is_billed_even_once_it_was_visited(extension: Path, port: int) -> None:
    """Every script of the stand-in asks its worker for a paid solve, those for the vendor's own frames included."""
    manifest: dict[str, Any] = copy.deepcopy(MANIFEST)
    manifest["content_scripts"][1]["matches"] = ["*://vendor.test/widget/*"]
    (extension / "manifest.json").write_text(json.dumps(manifest))
    (extension / "background.js").write_text(BILLING_WORKER)
    for script in ("page.js", "frame.js"):
        (extension / script).write_text("chrome.runtime.sendMessage('solve');")
    solver = {"api_key": KEY, "sites": ["named.test"], "extension_path": extension}
    provider = LocalBrowserProvider(executable_path=CHROMIUM, captcha_solver=solver)
    mapped = {"host-resolver-rules": "MAP *.test 127.0.0.1"}
    unnamed = ["other.test/", "vendor.test/widget/"]
    with provider.open(BrowserRequest(solve_captchas=True, provider_options=mapped)) as browser:
        endpoint = urlsplit(browser.cdp_url)
        assert endpoint.port is not None
        with CdpConnection(endpoint.port, endpoint.path) as cdp:
            for visit in (*unnamed, "named.test/first", *unnamed, "named.test/last"):
                host, _, path = visit.partition("/")
                _open_page(f"http://{host}:{port}/{path}", cdp)
        deadline = time.monotonic() + 10
        # A page's script may ask after the page has loaded. By the time the last one has, so have those before it.
        while "/last" not in "".join(billed := _in_extension(browser.cdp_url, "billed")):
            assert time.monotonic() < deadline, billed
            time.sleep(0.05)
    assert set(billed) == {f"http://named.test:{port}/first", f"http://named.test:{port}/last"}
