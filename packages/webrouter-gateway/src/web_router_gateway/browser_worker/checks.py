"""What has to hold before a worker listens. Each check raises :class:`WorkerRefused`, which says what to fix."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Iterable, Mapping
from pathlib import Path
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.x509.oid import ExtendedKeyUsageOID

from web_router.exceptions import WebRouterError
from web_router_gateway.browser_worker.actions import OpenSession
from web_router_gateway.browser_worker.browser import OpenBrowser
from web_router_gateway.browser_worker.constants import (
    CHECK_LIFETIME_SECONDS,
    ENV_PROXY,
    MSG_BAD_PROXY,
    MSG_CHROMIUM_STAYED,
    MSG_DIRECT,
    MSG_NO_CHROMIUM,
    MSG_NO_PROXY,
    MSG_TLS_USAGE,
    OUTSIDE,
    OUTSIDE_SECONDS,
    PROXY_SCHEME,
)


class WorkerRefused(Exception):
    """The worker will not run as it is set up."""


def proxy_address(environ: Mapping[str, str]) -> str:
    """The proxy every browser of this worker is sent through."""
    value = environ.get(ENV_PROXY, "")
    if not value:
        raise WorkerRefused(MSG_NO_PROXY)
    try:
        parts = urlsplit(value)
        plain = value == f"{PROXY_SCHEME}://{parts.netloc}" and bool(parts.hostname and parts.port)
    except ValueError:
        plain = False
    if not plain or set(value) & set("@=;,"):  # a user, or what Chromium reads as a list of proxies
        raise WorkerRefused(MSG_BAD_PROXY)  # without the value: it may hold a password
    return value


def refuse_client_certificate(file: Path) -> None:
    """Refuse a worker's own certificate that another worker would take for the Gateway's."""
    extensions = x509.load_pem_x509_certificate(file.read_bytes()).extensions
    usages = [extension.value for extension in extensions if isinstance(extension.value, x509.ExtendedKeyUsage)]
    if usages != [x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH])]:
        raise WorkerRefused(MSG_TLS_USAGE.format(file=file))


async def refuse_direct_connection(outside: Iterable[tuple[str, int]] = OUTSIDE) -> None:
    """Refuse a network that leads out by itself."""
    outside = tuple(outside)
    reached = await asyncio.gather(*(_answers(host, port) for host, port in outside))
    for (host, port), answered in zip(outside, reached, strict=True):
        if answered:
            raise WorkerRefused(MSG_DIRECT.format(address=f"{host}:{port}"))


async def _answers(host: str, port: int) -> bool:
    with contextlib.suppress(OSError, TimeoutError):
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), OUTSIDE_SECONDS)
        writer.close()
        return True
    return False


async def require_chromium(open_browser: OpenBrowser) -> None:
    """Start and stop a browser: Chromium exits at once where its sandbox cannot work."""
    try:
        handle = await open_browser(OpenSession(timeout=CHECK_LIFETIME_SECONDS))
    except WebRouterError as exc:
        raise WorkerRefused(MSG_NO_CHROMIUM.format(reason=exc)) from exc
    try:
        await handle.release()
    except WebRouterError as exc:
        raise WorkerRefused(MSG_CHROMIUM_STAYED.format(reason=exc)) from exc
