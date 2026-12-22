from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from tests.context._helpers import DESCRIPTION, KEY, _hit


@pytest.fixture(scope="module")
def context_http() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            query = payload["query"]
            assert self.path == "/v1/web/search"
            assert self.headers["Authorization"] == f"Bearer {KEY}"
            assert payload.get("highlightsOptions") == {"enabled": True}
            status = int(query.removeprefix("status-")) if query.startswith("status-") else 200
            if query == "slow":
                time.sleep(1)
            body = {"results": [_hit(passages=["Relevant passage"])]}
            if query == "unknown-code":
                body["results"].append(_hit("RATE_LIMITED_UPSTREAM"))
            elif query == "failed-passages":
                body["results"] = [_hit("TIMEOUT", ["stale passage"])]
            elif query == "malformed-code":
                body["results"] = [_hit({"private": KEY})]
            if status >= 400:
                body = {"error": f"Rejected {KEY!r}"}
            encoded = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Retry-After", "2")
            self.end_headers()
            with suppress(BrokenPipeError, ConnectionResetError):
                self.wfile.write(encoded)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture(scope="module")
def keyless_http() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            rich = payload["query"] == "keyless-rich"
            assert self.path == "/v1/web/search" and "Authorization" not in self.headers
            assert payload.get("highlightsOptions") == ({"enabled": True} if rich else None)
            body = (
                {"error": f"Rejected {KEY!r}"}
                if rich
                else {"results": [{"url": "https://example.com/source", "title": "Source", "description": DESCRIPTION}]}
            )
            encoded = json.dumps(body).encode()
            self.send_response(401 if rich else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
