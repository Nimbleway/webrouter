"""Refuse and log every network connection a process in the clean environment tries.

``check.py`` copies this file into the clean venv's site-packages beside a ``.pth`` line that imports it,
so the CLI, the probes and the stdio MCP server all start with it. It acts only when
``WEB_ROUTER_STANDALONE_NET_LOG`` names a file: each refused attempt is appended there, so an attempt the
library caught and fell back from still fails the check. Unix sockets stay open (no network is reached).
"""

from __future__ import annotations

import os
import socket
from typing import Any

_LOG = os.environ.get("WEB_ROUTER_STANDALONE_NET_LOG")


def _refuse(what: str, target: Any) -> None:
    if _LOG:
        with open(_LOG, "a", encoding="utf-8") as log:
            log.write(f"{os.getpid()} {what} {target!r}\n")
    raise OSError(f"standalone check: network {what} to {target!r} refused")


def _install() -> None:
    connect = socket.socket.connect
    connect_ex = socket.socket.connect_ex

    def guarded_connect(self: socket.socket, address: Any) -> None:
        if self.family != getattr(socket, "AF_UNIX", None):
            _refuse("connect", address)
        connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: Any) -> int:
        if self.family != getattr(socket, "AF_UNIX", None):
            _refuse("connect", address)
        return connect_ex(self, address)

    def guarded_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        _refuse("lookup", host)

    socket.socket.connect = guarded_connect  # type: ignore[method-assign]
    socket.socket.connect_ex = guarded_connect_ex  # type: ignore[method-assign]
    socket.getaddrinfo = guarded_getaddrinfo


if _LOG:
    _install()
