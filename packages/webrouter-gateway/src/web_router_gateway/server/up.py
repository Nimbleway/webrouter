"""``webrouter-gateway up``: open the store, bind both listeners, then serve until SIGTERM or SIGINT.

The store stays open, and a SQLite database owned, for as long as the listeners run. The router pool is built, and
both sockets bound, before anything is served, so a taken port or an unusable proxy fails the command cleanly instead
of leaving one listener up. One signal handler, installed here rather than by each uvicorn server, stops both; a
second signal changes nothing. Open requests get :data:`GRACEFUL_SHUTDOWN_SECONDS` to finish; then each one still open
is cancelled, and ``up`` waits up to :data:`CUT_OFF_SETTLE_SECONDS` for it to settle or give back its hold before it
exits. The admin listener serves the admin API and the private metrics; the data listener serves the REST API and the
request status reads. Both answer the probes. As they start, a background task begins charging the budget holds a
crashed call left behind, and does so again at a fixed interval until the stop, and another sends budget alerts;
neither listener waits for them. After both stop, open browser sessions are ended and settled, the pool's routers are
closed on this loop, and a background step still running gets a limited time to end (see
:mod:`web_router_gateway.periodic`).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import signal
import socket
import sys
from collections.abc import Iterator

import uvicorn
from starlette.types import ASGIApp
from uvicorn.config import LOGGING_CONFIG

from web_router_gateway.admin.app import build_admin_app
from web_router_gateway.auth import KeyCache
from web_router_gateway.config import GatewayConfig, load_config
from web_router_gateway.constants import PROG
from web_router_gateway.notifications import OpenDestination, open_destinations, send_alerts
from web_router_gateway.observability import observability, with_metrics, with_probes
from web_router_gateway.server.bind import check_binds
from web_router_gateway.server.constants import (
    CUT_OFF_SETTLE_SECONDS,
    EXIT_LISTENER,
    GRACEFUL_SHUTDOWN_SECONDS,
    KEEP_ALIVE_SECONDS,
    MSG_CANNOT_BIND,
    MSG_SERVING,
)
from web_router_gateway.server.data import DataPlane, open_data_plane, request_digester
from web_router_gateway.server.recovery import recover_every_interval
from web_router_gateway.storage.command import EXIT_STORE
from web_router_gateway.storage.errors import GatewayStoreError
from web_router_gateway.storage.store import Store, open_store
from web_router_gateway.storage.url import database_url, is_sqlite

STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)
PACKAGE_LOGGER = __name__.partition(".")[0]
"""The logger every Gateway module logs under."""


class ListenerBindError(Exception):
    """A listener's socket could not be bound; the message is safe to print."""


class _Listener(uvicorn.Server):
    """A uvicorn server that leaves signals to :func:`_serve`, so two can share one process."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


def run_up(args: argparse.Namespace) -> int:
    config = load_config(args.config).config
    check_binds(config)
    digester = request_digester(config)
    destinations = open_destinations(config.notifications)
    try:
        store = open_store(config, migrate_schema=is_sqlite(database_url(config)))
    except GatewayStoreError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return EXIT_STORE
    with store, contextlib.ExitStack() as bound:
        plane = open_data_plane(config, store.engine, digester)
        try:
            sockets = tuple(
                bound.enter_context(_bind(field, listener.host, listener.port))
                for field, listener in (("server.data", config.server.data), ("server.admin", config.server.admin))
            )
        except ListenerBindError as exc:
            print(f"{PROG}: {exc}", file=sys.stderr)
            return EXIT_LISTENER
        return asyncio.run(_serve(config, store, plane, destinations, sockets))


def _bind(field: str, host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, port))
    except OSError as exc:
        sock.close()
        raise ListenerBindError(MSG_CANNOT_BIND.format(field=field, host=host, port=port, reason=exc.strerror)) from exc
    return sock


def _listener(app: ASGIApp, config: GatewayConfig) -> _Listener:
    # Forwarded headers are the client-IP policy's to read, never uvicorn's. uvicorn sets up only its own loggers:
    # the Gateway's print through the same handler at the configured level. Applied again for the second listener,
    # the same setup replaces the handler rather than adding one.
    ours = {PACKAGE_LOGGER: {"handlers": ["default"], "level": config.logging.level}}
    level = config.logging.level.lower()
    settings = uvicorn.Config(
        app,
        log_config={**LOGGING_CONFIG, "loggers": {**LOGGING_CONFIG["loggers"], **ours}},
        lifespan="off",
        proxy_headers=False,
        log_level="info" if level == "debug" else level,
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
        timeout_keep_alive=KEEP_ALIVE_SECONDS,
    )
    for name in ("uvicorn.access", "uvicorn.error"):  # uvicorn logs WebSocket handshakes under the second
        logging.getLogger(name).addFilter(_without_query)
    return _Listener(settings)


def _without_query(record: logging.LogRecord) -> bool:
    """Cut the query string from what one of uvicorn's log lines names, whatever form the request's target has."""
    if isinstance(record.args, tuple):
        record.args = tuple(arg.partition("?")[0] if isinstance(arg, str) else arg for arg in record.args)
    return True


async def _serve(
    config: GatewayConfig,
    store: Store,
    plane: DataPlane,
    destinations: tuple[OpenDestination, ...],
    sockets: tuple[socket.socket, ...],
) -> int:
    obs = observability(config, store.engine, store.url)
    cache = KeyCache(store.engine)
    locked = frozenset(team.id for team in config.teams)
    admin_api = build_admin_app(store.engine, cache, timezone=config.budgets.timezone, locked_teams=locked)
    admin_app = with_metrics(with_probes(admin_api, obs.readiness), obs.endpoint)
    listeners = (_listener(with_probes(plane.app(cache), obs.readiness), config), _listener(admin_app, config))

    def stop() -> None:
        obs.readiness.drain()
        for listener in listeners:
            listener.should_exit = True

    loop = asyncio.get_running_loop()
    for stop_signal in STOP_SIGNALS:
        loop.add_signal_handler(stop_signal, stop)
    data, admin = config.server.data, config.server.admin
    serving = MSG_SERVING.format(
        data=f"{data.host}:{data.port}", admin=f"{admin.host}:{admin.port}", version=store.state.schema_version
    )
    alerts = send_alerts(store.engine, config.notifications.percents, destinations)
    background = [asyncio.create_task(task) for task in (recover_every_interval(store.engine), alerts)]
    print(f"{PROG}: {serving}", flush=True)
    obs.readiness.mark_ready()
    try:
        pairs = zip(listeners, sockets, strict=True)
        await asyncio.gather(*(listener.serve(sockets=[sock]) for listener, sock in pairs))
    finally:
        for task in background:
            task.cancel()
        await _finish_cut_off_calls(listeners)
        await plane.aclose()
        await asyncio.wait(background)
    return 0


async def _finish_cut_off_calls(listeners: tuple[_Listener, ...]) -> None:
    """Wait for the clean-up of each request the grace cut off, which ``asyncio.run`` would otherwise cancel."""
    open_calls = {task for listener in listeners for task in listener.server_state.tasks}
    if open_calls:
        await asyncio.wait(open_calls, timeout=CUT_OFF_SETTLE_SECONDS)
