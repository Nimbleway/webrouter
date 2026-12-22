"""A webhook receiver on loopback that records what it is sent and answers as a test tells it to."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

SECRET = "T000-secret-path"
"""Stands for the secret part of an address; no log, error or ``repr`` may show it."""
HANG_UP = 0
"""As a status: take the request, then close the connection without an answer."""


class Sink:
    def __init__(self, port: int) -> None:
        self.port = port
        self.url = f"http://127.0.0.1:{port}/{SECRET}"
        self.status = 200
        self.status_for: dict[str | None, int] = {}
        """The answer to one budget's alerts, in place of ``status``."""
        self.targets: list[str] = []
        """What each request line asked for: a whole address when it came to a proxy."""
        self.received: list[dict[str, Any]] = []
        self.arrived = threading.Event()
        self.answer = threading.Event()
        self.answer.set()

    @property
    def percents(self) -> list[int]:
        return [body["percent"] for body in self.received]


@contextmanager
def serving() -> Iterator[Sink]:
    class Handler(BaseHTTPRequestHandler):
        def do_CONNECT(self) -> None:
            sink.targets.append(self.path)
            self.send_error(403)

        def do_POST(self) -> None:
            sink.targets.append(self.path)
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            sink.received.append(body)
            sink.arrived.set()
            sink.answer.wait(10)
            if sink.status == HANG_UP:
                return
            self.send_response(sink.status_for.get(body.get("budget_id"), sink.status))
            self.send_header("Location", "/elsewhere")
            self.end_headers()

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    sink = Sink(server.server_port)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    try:
        yield sink
    finally:
        sink.answer.set()
        server.shutdown()
        thread.join()
        server.server_close()
