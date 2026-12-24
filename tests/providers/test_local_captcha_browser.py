"""``solve_captchas`` in a real Chromium, with a stand-in extension and no solver behind it."""

from __future__ import annotations

import copy
import dataclasses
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

from tests.providers.captcha_extension_helpers import (
    CAPSOLVER,
    KEY,
    MANIFEST,
    SITE,
    extension,
    no_solver_environment,
)
from tests.providers.local_browser_helpers import eventually
from web_router.constants_captcha import EXTENSION_PLACEHOLDER_KEY, SOLVER_EXTENSIONS
from web_router.exceptions import ConfigurationError
from web_router.providers import _local_captcha
from web_router.providers._local_cdp import CdpConnection
from web_router.providers._local_find import find_chromium
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

__all__ = ["extension", "no_solver_environment"]

SETTING_IN_USE = """(async () => {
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
        assert _in_extension(browser.cdp_url, SETTING_IN_USE) == EXTENSION_PLACEHOLDER_KEY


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


READ_SETTING = """(async () => {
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
    """Whether the extension's script runs on the page at ``url``, and what the page reads of its key setting."""
    return cdp.evaluate(READ_SETTING % extension_id, _open_page(url, cdp))


def test_only_a_page_on_a_named_site_meets_the_extension_and_it_reads_no_key(extension: Path, port: int) -> None:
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
    met, not_met = ["on", EXTENSION_PLACEHOLDER_KEY], ["off", "blocked"]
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


class _SiteAndSolver(_Page):
    """A site whose service worker posts to the solver as well, and the solver, noting what each request held."""

    received: list[dict[str, str]]

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("content-type", "text/javascript" if self.path == "/worker.js" else "text/html")
        self.end_headers()
        self.wfile.write(SITE_WORKER if self.path == "/worker.js" else b"<body>a page</body>")

    def do_POST(self) -> None:
        self.received.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
        self.send_response(204)
        self.end_headers()


SITE_WORKER = b"""
self.addEventListener("message", (event) => event.waitUntil(
  fetch(event.data.url, {method: "POST", mode: "no-cors", body: event.data.body})));
"""
SOLVING_WORKER = """chrome.runtime.onMessage.addListener(async (from) => {
  const text = await (await fetch(chrome.runtime.getURL("assets/config.js"))).text();
  const clientKey = text.match(/apiKey: "(.*)"/)[1];
  await fetch("%s", {method: "POST", mode: "no-cors", body: JSON.stringify({clientKey, from})});
});
"""
POST_FROM_THE_SITE = """(async () => {
  const [url, clientKey] = ["%s", "%s"];
  await fetch(url, {method: "POST", mode: "no-cors", body: JSON.stringify({clientKey, from: "site page"})});
  await navigator.serviceWorker.register("/worker.js");
  const {active} = await navigator.serviceWorker.ready;
  active.postMessage({url, body: JSON.stringify({clientKey, from: "site worker"})});
})()"""


def test_only_the_extensions_own_requests_to_the_solver_hold_the_key(
    extension: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also once its worker was stopped and runs again, and no longer once the connection adding the key is gone."""
    received: list[dict[str, str]] = []
    handler = type("Handler", (_SiteAndSolver,), {"received": received})

    def arrived(sender: str) -> str:
        assert eventually(lambda: any(body["from"] == sender for body in received), within=10), received
        return next(body["clientKey"] for body in received if body["from"] == sender)

    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        solver_url = f"http://solver.test:{server.server_port}/createTask"
        monkeypatch.setitem(SOLVER_EXTENSIONS, "capsolver", dataclasses.replace(CAPSOLVER, balance_url=solver_url))
        (extension / "background.js").write_text(SOLVING_WORKER % solver_url)
        (extension / "page.js").write_text("chrome.runtime.sendMessage(location.pathname);")
        solver = {"api_key": KEY, "sites": ["localhost", "named.test"], "extension_path": extension}
        provider = LocalBrowserProvider(executable_path=CHROMIUM, captcha_solver=solver)
        mapped = {"host-resolver-rules": "MAP *.test 127.0.0.1"}
        site = f"http://localhost:{server.server_port}"
        with provider.open(BrowserRequest(solve_captchas=True, provider_options=mapped)) as browser:
            endpoint = urlsplit(browser.cdp_url)
            assert endpoint.port is not None
            with CdpConnection(endpoint.port, endpoint.path) as cdp:
                page = _open_page(f"{site}/first", cdp)
                assert arrived("/first") == KEY
                cdp.evaluate(POST_FROM_THE_SITE % (solver_url, EXTENSION_PLACEHOLDER_KEY), page)
                assert arrived("site page") == arrived("site worker") == EXTENSION_PLACEHOLDER_KEY

                cdp.call("ServiceWorker.enable", session=page)
                cdp.call("ServiceWorker.stopAllWorkers", session=page)
                _open_page(f"{site}/restarted", cdp)
                assert arrived("/restarted") == KEY

                (launched,) = provider._sessions.values()
                on_disk = [path for path in launched.root.rglob("*") if path.is_file()]
                assert [path for path in on_disk if KEY.encode() in path.read_bytes()] == []
                assert launched.key_swap is not None
                launched.key_swap.close()
                # Not the site with a worker: Chromium never loads it again once a client that held requests has left.
                _open_page(f"http://named.test:{server.server_port}/dropped", cdp)
                assert arrived("/dropped") == EXTENSION_PLACEHOLDER_KEY
        server.shutdown()
