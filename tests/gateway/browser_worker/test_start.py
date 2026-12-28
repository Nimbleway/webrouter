"""What a worker checks before it listens, and who may connect once it does."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import ssl
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from cryptography.x509.oid import ExtendedKeyUsageOID, ObjectIdentifier

from tests.gateway.browser_worker.conftest import HERE, FakeHandle, Worker, write_certificates
from web_router.exceptions import ProviderError
from web_router_gateway.browser_worker import __main__ as entry
from web_router_gateway.browser_worker.checks import (
    WorkerRefused,
    proxy_address,
    refuse_direct_connection,
    require_chromium,
)
from web_router_gateway.browser_worker.constants import ENV_PROXY, OUTSIDE
from web_router_gateway.browser_worker.session import OnlySession

PROXY = "http://browser-egress:4750"
SERVER = ExtendedKeyUsageOID.SERVER_AUTH


@pytest.mark.parametrize("value", [PROXY, "http://Browser-Egress:4750", "http://[fd00::1]:4750"])
def test_the_proxy_is_read_from_the_environment(value: str) -> None:
    assert proxy_address({ENV_PROXY: value}) == value


@pytest.mark.parametrize(
    "value",
    [
        None,
        "browser-egress:4750",
        "https://browser-egress:4750",
        "http://browser-egress",
        "http://:4750",
        "http://browser-egress:0",
        "http://browser-egress:99999",
        "http://user:hunter22@browser-egress:4750",
        "http://browser-egress:4750/path",
        "http://browser=egress:4750",
        "http://browser;egress:4750",
        "http://browser,egress:4750",
    ],
)
def test_a_proxy_that_is_missing_or_not_a_plain_address_is_refused(value: str | None) -> None:
    with pytest.raises(WorkerRefused, match=ENV_PROXY) as refused:
        proxy_address({} if value is None else {ENV_PROXY: value})
    assert "hunter22" not in str(refused.value)


async def test_a_network_that_leads_out_by_itself_is_refused() -> None:
    server = await asyncio.start_server(lambda _reader, writer: writer.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    with pytest.raises(WorkerRefused, match=f"127.0.0.1:{port}"):
        await refuse_direct_connection([("127.0.0.1", 1), ("127.0.0.1", port)])
    server.close()
    await server.wait_closed()

    await refuse_direct_connection([("127.0.0.1", port)])


def test_both_kinds_of_address_are_tried() -> None:
    assert {ipaddress.ip_address(host).version for host, _ in OUTSIDE} == {4, 6}


async def test_an_address_that_never_answers_does_not_hold_the_start(monkeypatch: pytest.MonkeyPatch) -> None:
    async def silent(*_address: Any) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr("web_router_gateway.browser_worker.checks.OUTSIDE_SECONDS", 0.05)
    monkeypatch.setattr(asyncio, "open_connection", silent)
    await asyncio.wait_for(refuse_direct_connection(), 5)


async def test_a_chromium_that_does_not_start_is_refused_and_one_that_does_is_stopped() -> None:
    handle = FakeHandle()

    async def opens(_request: Any) -> Any:
        return handle

    async def fails(_request: Any) -> Any:
        raise ProviderError("local", "No usable sandbox!")

    await require_chromium(opens)
    assert handle.released == 1
    with pytest.raises(WorkerRefused, match=r"seccomp.*No usable sandbox!"):
        await require_chromium(fails)


async def test_a_chromium_that_does_not_stop_is_refused_without_blaming_its_sandbox() -> None:
    class Stays(FakeHandle):
        async def release(self) -> None:
            raise ProviderError("local", "it is still running")

    async def opens(_request: Any) -> Any:
        return Stays()

    with pytest.raises(WorkerRefused, match=r"^Chromium started.*did not stop: .*it is still running"):
        await require_chromium(opens)


@pytest.mark.parametrize("missing", ["ca.crt", "tls.crt", "tls.key"])
def test_a_worker_without_its_certificates_is_refused(worker: Worker, tmp_path: Path, missing: str) -> None:
    write_certificates(tmp_path, SERVER)
    (tmp_path / missing).unlink()
    with pytest.raises(WorkerRefused, match=str(tmp_path)):
        entry.server_config(OnlySession(worker._open, worker.finished.set), tmp_path)


def test_a_certificate_only_openssl_reads_is_refused(worker: Worker, tmp_path: Path) -> None:
    write_certificates(tmp_path, SERVER)
    (tmp_path / "tls.crt").write_text((tmp_path / "tls.crt").read_text().replace("CERTIFICATE", "TRUSTED CERTIFICATE"))
    with pytest.raises(WorkerRefused, match=str(tmp_path)):
        entry.server_config(OnlySession(worker._open, worker.finished.set), tmp_path)


@pytest.mark.parametrize(
    "usages", [(), (SERVER, ExtendedKeyUsageOID.CLIENT_AUTH), (ExtendedKeyUsageOID.ANY_EXTENDED_KEY_USAGE,)]
)
def test_a_certificate_that_could_command_another_worker_is_refused(
    worker: Worker, tmp_path: Path, usages: tuple[ObjectIdentifier, ...]
) -> None:
    write_certificates(tmp_path, *usages)
    with pytest.raises(WorkerRefused, match="serverAuth"):
        entry.server_config(OnlySession(worker._open, worker.finished.set), tmp_path)


async def test_only_a_client_with_a_certificate_of_the_same_authority_is_served(worker: Worker, tmp_path: Path) -> None:
    write_certificates(tmp_path, SERVER)
    write_certificates(tmp_path / "stranger", SERVER)
    async with listening(worker, tmp_path) as url:
        assert (await health(url, tmp_path, tmp_path)).status_code == 200
        for own in (None, tmp_path / "stranger"):
            with pytest.raises(httpx.TransportError):
                await health(url, tmp_path, own)


async def test_a_client_that_pools_its_connections_hardly_delays_the_exit(worker: Worker, tmp_path: Path) -> None:
    write_certificates(tmp_path, SERVER)
    async with client_of(tmp_path, tmp_path) as client:
        async with listening(worker, tmp_path) as url:
            assert (await client.post(url + HERE, json={"timeout": 60})).status_code == 201
            assert (await client.delete(url + HERE)).status_code == 204
            closed = time.monotonic()
        assert time.monotonic() - closed < 1.5

        async with listening(worker, tmp_path) as url:
            assert (await client.post(url + HERE, json={"timeout": 60})).status_code == 201
            left_open = time.monotonic()
        assert time.monotonic() - left_open < 5


@contextlib.asynccontextmanager
async def listening(worker: Worker, tls: Path) -> AsyncIterator[str]:
    config = entry.server_config(OnlySession(worker._open, lambda: setattr(server, "should_exit", True)), tls)
    config.host, config.port = "127.0.0.1", 0
    server = uvicorn.Server(config)
    serving = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    try:
        yield f"https://localhost:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        await serving


async def health(url: str, authority: Path, own: Path | None) -> httpx.Response:
    async with client_of(authority, own) as client:
        return await client.get(f"{url}/healthz")


def client_of(authority: Path, own: Path | None) -> httpx.AsyncClient:
    context = ssl.create_default_context(cafile=str(authority / "ca.crt"))
    if own is not None:
        context.load_cert_chain(own / "client.crt", own / "client.key")
    return httpx.AsyncClient(verify=context)
