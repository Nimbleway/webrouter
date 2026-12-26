"""Run a worker: check what it is set up with, serve one session, exit."""

from __future__ import annotations

import asyncio
import logging
import os
import ssl
import sys
from pathlib import Path

import uvicorn

from web_router_gateway.browser_worker.app import build_app
from web_router_gateway.browser_worker.browser import browser_opener
from web_router_gateway.browser_worker.checks import (
    WorkerRefused,
    proxy_address,
    refuse_client_certificate,
    refuse_direct_connection,
    require_chromium,
)
from web_router_gateway.browser_worker.constants import (
    EXIT_REFUSED,
    GRACEFUL_SHUTDOWN_SECONDS,
    MAX_VIEWER_MESSAGE,
    MSG_BAD_TLS,
    MSG_READY,
    TLS_CA,
    TLS_CERT,
    TLS_DIR,
    TLS_KEY,
    WORKER_HOST,
    WORKER_PORT,
    WORKER_PROG,
)
from web_router_gateway.browser_worker.session import OnlySession


def main() -> int:
    logging.basicConfig(level=logging.INFO, format=f"{WORKER_PROG}: %(message)s")
    try:
        open_browser = browser_opener(proxy_address(os.environ))
        session = OnlySession(open_browser, lambda: setattr(server, "should_exit", True))
        server = uvicorn.Server(server_config(session, TLS_DIR))
        asyncio.run(refuse_direct_connection())
        asyncio.run(require_chromium(open_browser))
    except WorkerRefused as exc:
        print(f"{WORKER_PROG}: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    print(f"{WORKER_PROG}: {MSG_READY.format(port=WORKER_PORT)}", flush=True)
    server.run()
    return 0


def server_config(session: OnlySession, tls: Path) -> uvicorn.Config:
    """HTTPS that only a client certificate of the installation's own CA opens."""
    config = uvicorn.Config(
        build_app(session),
        host=WORKER_HOST,
        port=WORKER_PORT,
        ssl_ca_certs=str(tls / TLS_CA),
        ssl_certfile=str(tls / TLS_CERT),
        ssl_keyfile=str(tls / TLS_KEY),
        ssl_cert_reqs=ssl.CERT_REQUIRED,
        lifespan="off",
        proxy_headers=False,
        access_log=False,
        log_level="warning",
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
        ws_max_size=MAX_VIEWER_MESSAGE,
        ws_per_message_deflate=False,
    )
    try:
        config.load()
        refuse_client_certificate(tls / TLS_CERT)
    except (OSError, ValueError) as exc:
        names = ", ".join((TLS_CA, TLS_CERT, TLS_KEY))
        raise WorkerRefused(
            MSG_BAD_TLS.format(folder=tls, reason=getattr(exc, "strerror", None) or exc, names=names)
        ) from exc
    return config


if __name__ == "__main__":
    sys.exit(main())
