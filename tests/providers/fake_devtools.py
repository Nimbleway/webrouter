"""A DevTools websocket with canned answers, for tests that launch no browser."""

from __future__ import annotations

import contextlib
import json
import socket
import threading
from typing import Any

PAGE = {"targetId": "P0", "type": "page", "url": "about:blank"}


class FakeDevTools:
    """A browser's DevTools websocket, answering each CDP call from ``answers`` and recording it.

    Sends an event before every answer, as a real browser may, so a client that
    takes the first frame for its reply fails here. An answer may be a function
    of the message it answers. ``sessions`` holds the session of each method's
    last call, and ``closed`` is set once the client hangs up.
    """

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.sessions: dict[str, str | None] = {}
        self.closed = threading.Event()
        self.paths: list[str] = []
        self._connection: socket.socket | None = None
        self._server = socket.create_server(("127.0.0.1", 0))
        self.port = self._server.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        with self._server, contextlib.suppress(OSError):
            connection, _ = self._server.accept()
            self._connection = connection
            with connection:
                buffer = b""
                while b"\r\n\r\n" not in buffer:
                    buffer += connection.recv(4096)
                self.paths.append(buffer.split(b" ", 2)[1].decode())
                connection.sendall(
                    b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n"
                )
                while True:
                    header = connection.recv(2)
                    if len(header) < 2:
                        self.closed.set()
                        return
                    size = header[1] & 0x7F
                    if size == 126:
                        size = int.from_bytes(connection.recv(2), "big")
                    mask = connection.recv(4)
                    body = b""
                    while len(body) < size:
                        body += connection.recv(size - len(body))
                    message = json.loads(bytes(byte ^ mask[i % 4] for i, byte in enumerate(body)))
                    self.sessions[message["method"]] = message.get("sessionId")
                    self.calls.append((message["method"], message["params"]))
                    answer = self.answers[message["method"]]
                    answer = answer(message) if callable(answer) else answer
                    self._frame(connection, {"method": "Target.targetCreated", "params": {"targetInfo": PAGE}})
                    self._frame(connection, {"id": message["id"], **answer})

    def emit(self, method: str, params: dict[str, Any], session: str | None = None) -> None:
        """Send an event of the browser's own accord. Between a test's calls only: frames are not interleaved."""
        assert self._connection is not None
        self._frame(self._connection, {"method": method, "params": params, "sessionId": session})

    def drop(self) -> None:
        """End the connection from the browser's side."""
        assert self._connection is not None
        self._connection.shutdown(socket.SHUT_RDWR)

    @staticmethod
    def _frame(connection: socket.socket, message: dict[str, Any]) -> None:
        payload = json.dumps(message).encode()
        length = bytes([len(payload)]) if len(payload) < 126 else bytes([126]) + len(payload).to_bytes(2, "big")
        connection.sendall(bytes([0x81]) + length + payload)
