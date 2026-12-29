"""Refuse and log every network attempt a process in the clean environment makes.

``check.py`` copies this file into the clean venv's site-packages beside a ``.pth`` line that imports it,
so the CLI, the probes and the stdio MCP server all start with it. It acts only when
``WEB_ROUTER_STANDALONE_NET_LOG`` names a file: each refused attempt is appended there, so an attempt the
library caught and fell back from still fails the check. It covers socket connects, sends that carry an
address (UDP ``sendto``, ``sendmsg``) and name lookups (``getaddrinfo``, ``gethostbyname``,
``gethostbyname_ex``, ``gethostbyaddr``); code that bypasses the ``socket`` module, such as a C extension
opening its own sockets, is not seen. Unix sockets stay open (no network is reached).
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


_connect, _connect_ex = socket.socket.connect, socket.socket.connect_ex
_sendto, _sendmsg = socket.socket.sendto, socket.socket.sendmsg


def _network(sock: socket.socket) -> bool:
    return sock.family != getattr(socket, "AF_UNIX", None)


def _guarded_connect(self: socket.socket, address: Any) -> None:
    if _network(self):
        _refuse("connect", address)
    _connect(self, address)


def _guarded_connect_ex(self: socket.socket, address: Any) -> int:
    if _network(self):
        _refuse("connect", address)
    return _connect_ex(self, address)


def _guarded_sendto(self: socket.socket, data: Any, *rest: Any) -> int:
    if _network(self):
        _refuse("send", rest[-1])
    return _sendto(self, data, *rest)  # type: ignore[call-overload]


def _guarded_sendmsg(self: socket.socket, buffers: Any, *rest: Any) -> int:
    if _network(self) and len(rest) > 2 and rest[2] is not None:
        _refuse("send", rest[2])
    return _sendmsg(self, buffers, *rest)


def _guarded_lookup(host: Any, *args: Any, **kwargs: Any) -> Any:
    _refuse("lookup", host)


def _install() -> None:
    socket.socket.connect = _guarded_connect  # type: ignore[method-assign]
    socket.socket.connect_ex = _guarded_connect_ex  # type: ignore[method-assign]
    socket.socket.sendto = _guarded_sendto  # type: ignore[method-assign,assignment]
    socket.socket.sendmsg = _guarded_sendmsg  # type: ignore[method-assign]
    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr"):
        setattr(socket, name, _guarded_lookup)


if _LOG:
    _install()
