"""``webrouter-gateway up``: open the store, then serve both listeners until SIGTERM or SIGINT.

The store stays open, and a SQLite database owned, for as long as the listeners run. One signal
handler, installed here rather than by each uvicorn server, marks the process draining and stops both.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import signal
import sys
from collections.abc import Iterator

import uvicorn
from starlette.applications import Starlette

from web_router_gateway.config import GatewayConfig, load_config
from web_router_gateway.constants import PROG
from web_router_gateway.server.bind import check_binds
from web_router_gateway.server.constants import EXIT_LISTENER, EXIT_STORE, MSG_SERVING
from web_router_gateway.server.probes import Health, admin_app, data_app
from web_router_gateway.storage.errors import GatewayStoreError
from web_router_gateway.storage.store import Store, open_store
from web_router_gateway.storage.url import database_url, is_sqlite

STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)


class _Listener(uvicorn.Server):
    """A uvicorn server that leaves signals to :func:`_serve`, so two can share one process."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


def run_up(args: argparse.Namespace) -> int:
    config = load_config(args.config).config
    check_binds(config)
    try:
        store = open_store(config, migrate_schema=is_sqlite(database_url(config)))
    except GatewayStoreError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return EXIT_STORE
    with store:
        return asyncio.run(_serve(config, store))


def _listener(app: Starlette, host: str, port: int, config: GatewayConfig) -> _Listener:
    # Forwarded headers are the client-IP policy's to read, never uvicorn's.
    settings = uvicorn.Config(
        app, host=host, port=port, lifespan="off", proxy_headers=False, log_level=config.logging.level.lower()
    )
    return _Listener(settings)


async def _serve(config: GatewayConfig, store: Store) -> int:
    health = Health(ready=True)
    data, admin = config.server.data, config.server.admin
    listeners = (
        _listener(data_app(health), data.host, data.port, config),
        _listener(admin_app(health), admin.host, admin.port, config),
    )

    def stop() -> None:
        health.draining = True
        for listener in listeners:
            listener.should_exit = True

    loop = asyncio.get_running_loop()
    for stop_signal in STOP_SIGNALS:
        loop.add_signal_handler(stop_signal, stop)
    serving = MSG_SERVING.format(
        data=f"{data.host}:{data.port}", admin=f"{admin.host}:{admin.port}", version=store.state.schema_version
    )
    print(f"{PROG}: {serving}", flush=True)
    try:
        await asyncio.gather(*(listener.serve() for listener in listeners))
    except SystemExit:  # uvicorn exits when it cannot bind; stop the other listener too
        stop()
        return EXIT_LISTENER
    return 0
