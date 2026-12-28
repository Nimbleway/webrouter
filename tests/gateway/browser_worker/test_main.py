"""The worker's command, from its start to its exit."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from cryptography.x509.oid import ExtendedKeyUsageOID

from tests.gateway.browser_worker.conftest import HERE, FakeHandle, write_certificates
from web_router_gateway.browser_worker import __main__ as entry
from web_router_gateway.browser_worker.checks import WorkerRefused
from web_router_gateway.browser_worker.constants import ENV_PROXY


def test_a_refused_worker_exits_before_it_listens(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(ENV_PROXY, raising=False)
    monkeypatch.setattr(uvicorn.Server, "run", lambda _self: pytest.fail("it listened"))

    assert entry.main() == 2
    assert ENV_PROXY in capsys.readouterr().err


@pytest.mark.parametrize("failing", ["refuse_direct_connection", "require_chromium"])
def test_a_start_check_that_fails_keeps_the_worker_from_listening(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, failing: str
) -> None:
    async def refuses(*_: Any) -> None:
        raise WorkerRefused("not like this")

    start_with(monkeypatch, tmp_path, lambda _self: pytest.fail("it listened"))
    monkeypatch.setattr(entry, failing, refuses)

    assert entry.main() == 2


def test_the_worker_exits_once_its_session_has_ended(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def one_session(server: uvicorn.Server) -> None:
        transport = httpx.ASGITransport(server.config.app)  # type: ignore[arg-type]
        async with httpx.AsyncClient(transport=transport, base_url="https://worker") as client:
            await client.post(HERE, json={"timeout": 60})
            assert not server.should_exit
            await client.delete(HERE)
        assert server.should_exit

    ran: list[bool] = []
    start_with(monkeypatch, tmp_path, lambda self: ran.append(asyncio.run(one_session(self)) is None))

    assert (entry.main(), ran) == (0, [True])


def start_with(monkeypatch: pytest.MonkeyPatch, tls: Path, run: Callable[[uvicorn.Server], None]) -> None:
    """Set a worker up so that both checks pass, with a stand-in browser and ``run`` in place of the listener."""

    async def passes(*_: Any) -> None: ...

    async def opens(_request: Any) -> Any:
        return FakeHandle()

    write_certificates(tls, ExtendedKeyUsageOID.SERVER_AUTH)
    monkeypatch.setenv(ENV_PROXY, "http://browser-egress:4750")
    monkeypatch.setattr(entry, "TLS_DIR", tls)
    monkeypatch.setattr(entry, "browser_opener", lambda _proxy: opens)
    monkeypatch.setattr(entry, "refuse_direct_connection", passes)
    monkeypatch.setattr(entry, "require_chromium", passes)
    monkeypatch.setattr(uvicorn.Server, "run", run)
