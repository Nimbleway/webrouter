"""A vendor behind TLS and an HTTP proxy, both on loopback, with every other destination refused."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from tests.tls_helpers import self_signed_certificate

HOSTS = ("api.tavily.com", "api.datadoghq.com")
LOOPBACK = "127.0.0.1"
CONNECTED = b"HTTP/1.1 200 Connection established\r\n\r\n"
ANSWER = b'{"valid": true, "results": [{"title": "t", "url": "https://example.com/", "content": "c"}]}'


@dataclass
class ProxyNet:
    """What a test sees of the network."""

    proxy: asyncio.Server
    ca: Path
    """The one certificate the vendor serves, and so the CA that has to be trusted to reach it."""
    tunnels: list[bytes] = field(default_factory=list)
    """The head of every request the proxy received."""
    greeting: bytes = CONNECTED
    """The proxy's answer to a CONNECT."""

    @property
    def called(self) -> list[bytes]:
        """The host and port of every tunnel asked for."""
        return [head.split(b" ")[1] for head in self.tunnels]


def block_egress(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Refuse every destination but loopback, and return the hosts tried: those called without the proxy."""
    direct: list[str] = []
    connect, lookup = socket.socket.connect, socket.getaddrinfo

    def guarded_connect(self: socket.socket, address: Any) -> None:
        if not ipaddress.ip_address(address[0]).is_loopback:
            direct.append(address[0])
            raise ConnectionRefusedError("direct egress is blocked")
        connect(self, address)

    def guarded_lookup(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host != LOOPBACK:
            direct.append(host.decode() if isinstance(host, bytes) else host)
            raise socket.gaierror("direct egress is blocked")
        return lookup(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_lookup)
    return direct


async def _answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    await reader.readuntil(b"\r\n\r\n")
    head = f"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: {len(ANSWER)}\r\n\r\n"
    writer.write(head.encode() + ANSWER)
    await writer.drain()
    writer.close()


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    writer.close()


@asynccontextmanager
async def proxy_net(folder: Path) -> AsyncIterator[ProxyNet]:
    """The running network. Any CONNECT is tunnelled to the one vendor."""
    ca, key = self_signed_certificate(folder, HOSTS)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(ca, key)
    vendor = await asyncio.start_server(_answer, LOOPBACK, 0, ssl=context)

    async def tunnel(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        net.tunnels.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(net.greeting)
        await writer.drain()
        if net.greeting != CONNECTED:
            writer.close()
            return
        up_reader, up_writer = await asyncio.open_connection(*vendor.sockets[0].getsockname())
        await asyncio.gather(_pipe(reader, up_writer), _pipe(up_reader, writer), return_exceptions=True)

    proxy = await asyncio.start_server(tunnel, LOOPBACK, 0)
    net = ProxyNet(proxy, ca)
    try:
        yield net
    finally:
        proxy.close()
        vendor.close()
