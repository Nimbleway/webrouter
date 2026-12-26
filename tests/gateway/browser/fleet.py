"""Browser workers for the Gateway's sessions: each the worker's real API over a browser that only records."""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.x509.oid import ExtendedKeyUsageOID
from tests.gateway.browser_worker.conftest import Worker, write_certificates

from web_router_gateway.browser import constants, worker_session

FIRST, SECOND = "browser-worker-1", "browser-worker-2"
MINUTE_USD, MINUTE = 0.002, 2000
"""What the operator says a minute costs, in dollars and in micros."""


def gateway_certificates(folder: Path) -> Path:
    """What the Gateway proves itself with, beside a worker's certificates of the same authority."""
    write_certificates(folder / "worker", ExtendedKeyUsageOID.SERVER_AUTH)
    own = folder / "gateway"
    own.mkdir()
    for source, target in (("ca.crt", "ca.crt"), ("client.crt", "tls.crt"), ("client.key", "tls.key")):
        shutil.copy(folder / "worker" / source, own / target)
    return own


class Fleet:
    """The workers by host name. One that is not in :attr:`workers` cannot be reached."""

    def __init__(self, certificates: Path) -> None:
        self.certificates = certificates
        self.workers = {FIRST: Worker()}
        self.asked: list[tuple[str, str]] = []
        self.answering: Callable[[httpx.Request], Any] | None = None
        """When set, what answers in place of the workers."""

    def section(self, **more: Any) -> dict[str, Any]:
        """The ``browser`` section of gateway.yaml that sends sessions here."""
        addresses = {"addresses": [FIRST, SECOND], "certificates": str(self.certificates), "minute_usd": MINUTE_USD}
        return {"enabled": True, "vendors": ["workers"], "workers": addresses, **more}

    def restart(self) -> None:
        """Start again each worker whose session ended, as Docker does."""
        self.workers = {name: Worker() if one.finished.is_set() else one for name, one in self.workers.items()}

    @property
    def one(self) -> Worker:
        return self.workers[FIRST]

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append((request.method, request.url.host))
        if self.answering is not None:
            answer: httpx.Response = await self.answering(request)
            return httpx.Response(answer.status_code, headers=answer.headers, stream=answer.stream)  # not read yet
        if request.url.host not in self.workers:
            raise httpx.ConnectError("no such host", request=request)
        return await httpx.ASGITransport(self.workers[request.url.host].app).handle_async_request(request)


@pytest.fixture
def fleet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Fleet]:
    fleet = Fleet(gateway_certificates(tmp_path))
    transport = httpx.MockTransport(fleet)
    monkeypatch.setattr(worker_session, "_client", lambda _tls: httpx.AsyncClient(transport=transport))
    monkeypatch.setattr(constants, "WORKER_RETRY_SECONDS", 0.01)
    monkeypatch.setattr(constants, "WORKER_WAIT_SECONDS", 0.05)
    yield fleet


async def until(condition: Callable[[], Any]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)
