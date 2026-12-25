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
from cryptography.x509.oid import NameOID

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
    released: int = 0

    def on_connect(self, _callback: Callable[..., Any]) -> None: ...

    async def release(self) -> None:
        self.released += 1

    def __getattr__(self, name: str) -> Any:
        async def act(**arguments: Any) -> PageState:
            self.calls.append((name, arguments))
            if self.gate is not None:
                await self.gate.wait()
            if self.raises is not None:
                raise self.raises
            return PageState(url="https://example.com/", title=name)

        return act


@dataclass
class Worker:
    """The worker under test. ``opening`` is what its browser's start does before the handle is there."""

    handle: FakeHandle = field(default_factory=FakeHandle)
    opened: list[OpenSession] = field(default_factory=list)
    finished: asyncio.Event = field(default_factory=asyncio.Event)
    opening: Callable[[], Any] | None = None
    client: httpx.AsyncClient = field(init=False)

    def __post_init__(self) -> None:
        app = build_app(OnlySession(self._open, self.finished.set))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="https://worker")

    async def _open(self, request: OpenSession) -> Any:
        self.opened.append(request)
        if self.opening is not None:
            await self.opening()
        return self.handle

    async def post(self, path: str, body: Any = None) -> httpx.Response:
        return await self.client.post(path, json={} if body is None else body)

    async def start(self, timeout: float = 60) -> None:
        assert (await self.post(HERE, {"timeout": timeout})).status_code == 201


@pytest.fixture
async def worker() -> AsyncIterator[Worker]:
    worker = Worker()
    async with worker.client:
        yield worker


def write_certificates(folder: Path) -> None:
    """An authority of its own, and one certificate for ``localhost`` that it signed."""
    folder.mkdir(exist_ok=True)
    authority, leaf = (ec.generate_private_key(ec.SECP256R1()) for _ in range(2))
    names = {key: x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, key)]) for key in ("authority", "localhost")}
    now = datetime.datetime.now(datetime.UTC)
    for file, key, name, extension in (
        ("ca.crt", authority, "authority", x509.BasicConstraints(ca=True, path_length=None)),
        ("tls.crt", leaf, "localhost", x509.SubjectAlternativeName([x509.DNSName("localhost")])),
    ):
        builder = x509.CertificateBuilder(
            names["authority"], names[name], key.public_key(), x509.random_serial_number()
        )
        builder = builder.not_valid_before(now - datetime.timedelta(hours=1)).not_valid_after(
            now + datetime.timedelta(hours=1)
        )
        certificate = builder.add_extension(extension, critical=False).sign(authority, hashes.SHA256())
        (folder / file).write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    (folder / "tls.key").write_bytes(
        leaf.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
