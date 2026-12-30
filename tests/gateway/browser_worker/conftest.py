"""A browser session that only records what it is asked, and the worker's real API over it."""

from __future__ import annotations

import asyncio
import datetime
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from starlette.applications import Starlette

from web_router.types_page import PageState
from web_router_gateway.browser_worker.actions import OpenSession
from web_router_gateway.browser_worker.app import build_app
from web_router_gateway.browser_worker.session import OnlySession

HERE = "/session/" + "a" * 20
OTHER = "/session/" + "b" * 20


@dataclass
class FakeHandle:
    """Stands for a browser: ``raises`` is what the next action fails with, ``gate`` holds actions until it is set."""

    cdp_url: str = "http://127.0.0.1:9333"
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    raises: Exception | None = None
    gate: asyncio.Event | None = None
    answers: dict[str, Any] = field(default_factory=dict)
    released: int = 0
    connected: Callable[..., Any] | None = None

    def on_connect(self, callback: Callable[..., Any]) -> None:
        self.connected = callback

    async def release(self) -> None:
        self.released += 1

    def __getattr__(self, name: str) -> Any:
        async def act(**arguments: Any) -> PageState:
            self.calls.append((name, arguments))
            if self.gate is not None:
                await self.gate.wait()
            if self.raises is not None:
                raise self.raises
            return self.answers.get(name) or PageState(url="https://example.com/", title=name)

        return act


@dataclass
class Worker:
    """The worker under test. ``opening`` is what its browser's start does before the handle is there."""

    handle: FakeHandle = field(default_factory=FakeHandle)
    opened: list[OpenSession] = field(default_factory=list)
    finished: asyncio.Event = field(default_factory=asyncio.Event)
    opening: Callable[[], Any] | None = None
    app: Starlette = field(init=False)
    client: httpx.AsyncClient = field(init=False)

    def __post_init__(self) -> None:
        self.app = build_app(OnlySession(self._open, self.finished.set))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(self.app), base_url="https://worker")

    async def _open(self, request: OpenSession) -> Any:
        self.opened.append(request)
        if self.opening is not None:
            await self.opening()
        return self.handle

    async def post(self, path: str, body: Any = None) -> httpx.Response:
        return await self.client.post(path, json={} if body is None else body)

    async def start(self, timeout: float = 60) -> None:
        assert (await self.post(HERE, {"timeout": timeout})).status_code == 201
        self.handle.calls.clear()  # the first is the worker's own, to connect


@pytest.fixture
async def worker() -> AsyncIterator[Worker]:
    worker = Worker()
    async with worker.client:
        yield worker


def write_certificates(folder: Path, *usages: x509.ObjectIdentifier) -> None:
    """An authority of its own, a certificate it signed for ``localhost``, for ``usages``, and one for a client."""
    folder.mkdir(exist_ok=True)
    keys = {file: ec.generate_private_key(ec.SECP256R1()) for file in ("ca", "tls", "client")}
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "authority")])
    now, hour = datetime.datetime.now(datetime.UTC), datetime.timedelta(hours=1)
    authority = keys["ca"].public_key()
    extensions: dict[str, list[x509.ExtensionType]] = {
        "ca": [
            x509.BasicConstraints(ca=True, path_length=None),
            x509.KeyUsage(False, False, False, False, False, True, False, False, False),  # signs certificates
            x509.SubjectKeyIdentifier.from_public_key(authority),
        ],
        "tls": [x509.SubjectAlternativeName([x509.DNSName("localhost")])]
        + ([x509.ExtendedKeyUsage(usages)] if usages else []),
        "client": [x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH])],
    }
    for file, key in keys.items():
        name = issuer if file == "ca" else x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, file)])
        builder = x509.CertificateBuilder(issuer, name, key.public_key(), x509.random_serial_number())
        builder = builder.not_valid_before(now - hour).not_valid_after(now + hour)
        # Python 3.13 and later refuse a certificate without its authority's key id, and an authority without a usage.
        for extension in (*extensions[file], x509.AuthorityKeyIdentifier.from_issuer_public_key(authority)):
            builder = builder.add_extension(
                extension, critical=isinstance(extension, x509.BasicConstraints | x509.KeyUsage)
            )
        certificate = builder.sign(keys["ca"], hashes.SHA256())
        (folder / f"{file}.crt").write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
        (folder / f"{file}.key").write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
