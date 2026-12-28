"""``up`` marks the replica ready, drains on a stop signal, and keeps idle connections open long enough."""

from __future__ import annotations

import asyncio
import os
import signal
import socket
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.engine import URL
from starlette.applications import Starlette

from tests.gateway.storage.conftest import sqlite_target
from web_router_gateway.config import GatewayConfig
from web_router_gateway.observability import Observability, Phase, observability
from web_router_gateway.requests import RequestDigester
from web_router_gateway.server import up
from web_router_gateway.server.constants import KEEP_ALIVE_SECONDS
from web_router_gateway.server.data import open_data_plane
from web_router_gateway.storage import open_store


async def test_a_stop_signal_drains_readiness_before_the_listeners_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[Observability] = []
    seen_at_stop: list[Phase] = []

    def capture(config: GatewayConfig, engine: Engine, url: URL) -> Observability:
        built.append(observability(config, engine, url))
        return built[0]

    async def serve(self: up._Listener, **_: Any) -> None:
        while not self.should_exit:
            await asyncio.sleep(0.01)
        seen_at_stop.append(built[0].readiness.phase)

    monkeypatch.setattr(up, "observability", capture)
    monkeypatch.setattr(up._Listener, "serve", serve)
    target = sqlite_target(tmp_path)
    with open_store(target.config, migrate_schema=True) as store, socket.socket() as a, socket.socket() as b:
        plane = open_data_plane(target.config, store.engine, RequestDigester((b"test-readiness",)))
        serving = asyncio.create_task(up._serve(target.config, store, plane, (), (a, b)))
        await asyncio.sleep(0.05)
        assert built[0].readiness.phase is Phase.READY
        os.kill(os.getpid(), signal.SIGTERM)
        assert await serving == 0
    assert seen_at_stop == [Phase.DRAINING, Phase.DRAINING]


GOOGLE_CLOUD_BACKEND_KEEPALIVE_SECONDS = 600


def test_the_listener_keeps_an_idle_connection_open_longer_than_a_load_balancer_does() -> None:
    # A proxy that reuses a connection the Gateway is closing answers 502.
    listener = up._listener(Starlette(), GatewayConfig.model_validate({}))
    assert listener.config.timeout_keep_alive == KEEP_ALIVE_SECONDS > GOOGLE_CLOUD_BACKEND_KEEPALIVE_SECONDS
