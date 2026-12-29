"""A release host on this machine and an empty cache, for tests of the extension's download."""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from pydantic import SecretStr

from tests.providers.captcha_extension_helpers import CAPSOLVER, KEY, SITE, zipped
from web_router.providers import _captcha_download
from web_router.providers._captcha_extension import ResolvedSolver

ARCHIVE = "capsolver-1.17.2.zip"
PARTIAL = "capsolver-1.17.2.partial"
SLOW_BYTES, SLOW_GAP = 100, 0.02
"""A slow host sends this many bytes this many seconds apart: 2 s in all, and never long without one."""


class Host:
    """What the release host serves, and how often it was asked."""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.status = 200
        self.delay = 0.0
        self.slow = ""
        """The part sent a byte at a time: "headers", "body" or neither."""
        self.closing = threading.Event()
        self.dropped = threading.Event()
        """Set once a client hangs up on a slow answer."""
        self.requests = 0
        self.url = ""


@pytest.fixture
def host(extension: Path, tmp_path: Path) -> Iterator[Host]:
    served = Host(zipped(extension, tmp_path / "release.zip").read_bytes())

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/release.zip":
                self.send_response(302)
                self.send_header("Location", "/stored.zip")
                self.end_headers()
                return
            served.requests += 1
            time.sleep(served.delay)
            if served.slow:
                self.answer_slowly()
                return
            self.send_response(served.status)
            self.send_header("Content-Length", str(len(served.body)))
            self.end_headers()
            self.wfile.write(served.body)

        def answer_slowly(self) -> None:
            start = b"HTTP/1.0 200 OK\r\nX-Slow: "
            slow, rest = b"x" * SLOW_BYTES, b"\r\n\r\n" + served.body
            if served.slow == "body":
                start += b"no\r\n\r\n"
                slow, rest = served.body[:SLOW_BYTES], served.body[SLOW_BYTES:]
            try:
                self.wfile.write(start)
                for byte in slow:
                    self.wfile.write(bytes([byte]))
                    if served.closing.wait(SLOW_GAP):
                        return
                self.wfile.write(rest)
            except OSError:
                served.dropped.set()

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    served.url = f"http://127.0.0.1:{server.server_port}/release.zip"
    yield served
    served.closing.set()
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "cache" / "extensions"
    monkeypatch.setattr(_captcha_download, "_cache", lambda: folder)
    return folder


@pytest.fixture
def solver(host: Host) -> ResolvedSolver:
    release = replace(CAPSOLVER.release, url=host.url, sha256=hashlib.sha256(host.body).hexdigest())
    return ResolvedSolver(replace(CAPSOLVER, release=release), SecretStr(KEY), (SITE,), None)
