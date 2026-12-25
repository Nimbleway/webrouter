"""Steel's session API on loopback, whose browsers are real Chromium processes on this machine.

``python -m tests.gateway.server.fake_steel [up arguments]`` runs ``webrouter-gateway up`` with its Steel backend
pointed at the :class:`FakeSteel` that :data:`API_VARIABLE` names.
"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from web_router import WebRouter
from web_router.providers.base import BrowserHandle
from web_router.providers.steel import SteelBrowserProvider
from web_router.types import BrowserRequest, BrowserSession
from web_router_gateway.cli import main

API_VARIABLE = "GW_TEST_STEEL_URL"
PAGES = Path(__file__).parents[2] / "fixtures" / "browser"


class FakeSteel(ThreadingHTTPServer):
    """Opens, reports and releases sessions, and serves the fixture pages under ``/pages/``."""

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self.server_address[1]}"
        self.router = WebRouter("local", use_environment=False)
        self.opens: list[dict[str, Any]] = []
        self.running: dict[str, BrowserHandle] = {}
        self.cdp_urls: list[str] = []
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.shutdown()
        self.server_close()
        for browser in self.running.values():
            browser.release()


class _Handler(BaseHTTPRequestHandler):
    server: FakeSteel

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        *_, session_id, action = self.path.split("/")
        if action == "release":
            self.server.running.pop(session_id).release()
            return self._answer({"success": True})
        self.server.opens.append(json.loads(body))
        browser = self.server.router.open_browser("local")
        opened = f"steel-session-{len(self.server.opens)}"
        self.server.running[opened] = browser
        self.server.cdp_urls.append(browser.cdp_url)
        self._answer({"id": opened, "websocketUrl": browser.cdp_url, "sessionViewerUrl": f"{self.server.url}/view"})

    def do_GET(self) -> None:
        name = self.path.rsplit("/", 1)[-1]
        if self.path.startswith("/pages/") and (PAGES / name).is_file():
            return self._send((PAGES / name).read_bytes(), "text/html")
        self._answer({"id": name, "status": "live" if name in self.server.running else "released"})

    def _answer(self, payload: dict[str, Any]) -> None:
        self._send(json.dumps(payload).encode(), "application/json")

    def _send(self, body: bytes, kind: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: Any) -> None:
        pass


def _to_session(self: SteelBrowserProvider, request: BrowserRequest, payload: dict[str, Any]) -> BrowserSession:
    """Steel's own answer, connected to at the Chromium the fake opened instead of at Steel's fixed host."""
    session = _steels(self, request, payload)
    return session.model_copy(update={"cdp_url": SecretStr(payload["websocketUrl"])})


_steels = SteelBrowserProvider._to_session

if __name__ == "__main__":
    SteelBrowserProvider.base_url = os.environ[API_VARIABLE]
    SteelBrowserProvider._to_session = _to_session  # type: ignore[method-assign]
    raise SystemExit(main())
