"""Minimal CDP client for local Chromium startup and shutdown."""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import os
import socket
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from web_router.constants import (
    LOCAL_BROWSER_STARTUP_POLL,
    LOCAL_BROWSER_TERMINATE_TIMEOUT,
    LOCAL_CDP_HANDSHAKE,
    LOCAL_CDP_HOST,
    LOCAL_CDP_TIMEOUT,
    LOCAL_DEVTOOLS_PORT_FILE,
    MSG_LOCAL_CDP_CLOSED,
    MSG_LOCAL_VIEWPORT_NO_PAGE,
)
from web_router.constants_local import MSG_LOCAL_PROFILE_CLOSE_FALLBACK


class CdpError(Exception):
    pass


class CdpConnection:
    """Drive Chromium at startup and shutdown over a stdlib websocket to its loopback endpoint.

    Only what Chrome sends back is read: unfragmented frames, unmasked, events
    ahead of an answer kept for :meth:`events`. Not a general client, so opening
    a session never needs Playwright.
    """

    def __init__(self, port: int, path: str) -> None:
        self._deadline: float | None = time.monotonic() + LOCAL_CDP_TIMEOUT
        self._sock = socket.create_connection((LOCAL_CDP_HOST, port), timeout=LOCAL_CDP_TIMEOUT)
        self._buffer = b""
        self._last_id = 0
        self._early: list[dict[str, Any]] = []
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            self._sock.sendall(LOCAL_CDP_HANDSHAKE.format(path=path, host=LOCAL_CDP_HOST, port=port, key=key).encode())
            while b"\r\n\r\n" not in self._buffer:
                self._receive()
            head, self._buffer = self._buffer.split(b"\r\n\r\n", 1)
            status = head.split(b"\r\n", 1)[0].decode(errors="replace")
            if status.split(" ")[1:2] != ["101"]:
                raise CdpError(status)
        except BaseException:
            self._sock.close()
            raise

    def __enter__(self) -> CdpConnection:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """End the connection, also under a thread that is waiting in :meth:`events`."""
        with contextlib.suppress(OSError):
            self._sock.shutdown(socket.SHUT_RDWR)
        self._sock.close()

    def first_page(self) -> str:
        # The start page can register a moment after the endpoint listens.
        while True:
            targets = self.call("Target.getTargets")["targetInfos"]
            page = next((target["targetId"] for target in targets if target["type"] == "page"), None)
            if page is not None:
                return str(page)
            if self._deadline is not None and time.monotonic() >= self._deadline:
                raise CdpError(MSG_LOCAL_VIEWPORT_NO_PAGE)
            time.sleep(LOCAL_BROWSER_STARTUP_POLL)

    def call(self, method: str, params: dict[str, Any] | None = None, *, session: str | None = None) -> dict[str, Any]:
        """One command's result: the browser's own, or that of the attached target ``session`` names."""
        self.send(method, params, session=session)
        while True:
            reply = json.loads(self._read_frame())
            if reply.get("id") != self._last_id:
                self._early.append(reply)
                continue
            if "error" in reply:
                raise CdpError(f"{method}: {reply['error'].get('message', reply['error'])}")
            result: dict[str, Any] = reply["result"]
            return result

    def send(self, method: str, params: dict[str, Any] | None = None, *, session: str | None = None) -> None:
        """Send one command, and leave its answer among the :meth:`events`."""
        self._last_id += 1
        message = {"id": self._last_id, "method": method, "params": params or {}}
        self._send(json.dumps(message | ({"sessionId": session} if session else {})).encode())

    def events(self) -> Iterator[dict[str, Any]]:
        """Everything the browser sent ahead of an answer, then all it sends from here on, however long it takes.

        Ends only with the connection, by an error.
        """
        self._deadline = None
        early, self._early = self._early, []
        yield from early
        while True:
            yield json.loads(self._read_frame())

    def attach(self, target: str) -> str:
        """A session on ``target``, which :meth:`call` and :meth:`evaluate` take until this connection closes."""
        return str(self.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"])

    def evaluate(self, expression: str, session: str) -> Any:
        """The value of ``expression`` in an attached target, awaited when it is a promise."""
        params = {"expression": expression, "returnByValue": True, "awaitPromise": True}
        answer = self.call("Runtime.evaluate", params, session=session)
        if "exceptionDetails" in answer:
            raise CdpError(answer["exceptionDetails"].get("text", ""))
        return answer["result"].get("value")

    def _send(self, payload: bytes) -> None:
        # A client's frames must be masked; the browser drops the connection over one that is not.
        mask = os.urandom(4)
        size = len(payload)
        if size < 126:
            length = bytes([0x80 | size])
        elif size < 1 << 16:
            length = bytes([0x80 | 126]) + size.to_bytes(2, "big")
        else:
            length = bytes([0x80 | 127]) + size.to_bytes(8, "big")
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self._sock.sendall(bytes([0x81]) + length + mask + masked)

    def _read_frame(self) -> bytes:
        while True:
            opcode, size = self._take(2)
            if size & 0x7F == 126:
                length = int.from_bytes(self._take(2), "big")
            elif size & 0x7F == 127:
                length = int.from_bytes(self._take(8), "big")
            else:
                length = size & 0x7F
            payload = self._take(length)
            if opcode & 0x0F == 0x8:
                raise CdpError(MSG_LOCAL_CDP_CLOSED)
            if opcode & 0x0F == 0x1:
                return payload

    def _take(self, count: int) -> bytes:
        while len(self._buffer) < count:
            self._receive()
        chunk, self._buffer = self._buffer[:count], self._buffer[count:]
        return chunk

    def _receive(self) -> None:
        remaining = None if self._deadline is None else self._deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            raise TimeoutError
        self._sock.settimeout(remaining)
        data = self._sock.recv(65536)
        if not data:
            raise CdpError(MSG_LOCAL_CDP_CLOSED)
        self._buffer += data


def read_port_file(profile: Path) -> tuple[int, str] | None:
    """The port and path of the DevTools endpoint a browser wrote into its ``profile``, once they are complete."""
    try:
        lines = (profile / LOCAL_DEVTOOLS_PORT_FILE).read_text().splitlines()
    except OSError:
        return None
    # The browser may be caught halfway through writing it; a later poll sees the whole file.
    if len(lines) < 2 or not lines[0].isdigit() or not lines[1].startswith("/"):
        return None
    return int(lines[0]), lines[1]


def close_browser(process: subprocess.Popen[bytes], endpoint: tuple[int, str] | None) -> None:
    """Give Chromium a chance to flush its profile before stopping its process."""
    if endpoint is None or process.poll() is not None:
        return
    try:
        with CdpConnection(*endpoint) as cdp, contextlib.suppress(CdpError):
            cdp.call("Browser.close")
        process.wait(timeout=LOCAL_BROWSER_TERMINATE_TIMEOUT)
    except (OSError, ValueError, KeyError, CdpError, subprocess.TimeoutExpired):
        if process.poll() is None:
            logging.getLogger(__name__).warning(MSG_LOCAL_PROFILE_CLOSE_FALLBACK)
