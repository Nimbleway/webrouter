"""``up`` marks the replica ready, runs its workers, drains on a stop signal, and keeps idle connections open long
enough."""

from __future__ import annotations

import asyncio
import os
import signal
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, select, update
from sqlalchemy.engine import URL
from starlette.applications import Starlette

from tests.gateway.storage.conftest import sqlite_target
from web_router_gateway.auth import create_virtual_key
from web_router_gateway.config import GatewayConfig
from web_router_gateway.observability import Observability, Phase, observability
from web_router_gateway.requests import RequestDigester
from web_router_gateway.server import dormant, up
from web_router_gateway.server.constants import KEEP_ALIVE_SECONDS
from web_router_gateway.server.data import open_data_plane
from web_router_gateway.storage import open_store
from web_router_gateway.storage.models import virtual_key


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


async def test_up_warns_about_an_unused_key_while_it_serves(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def serve(self: up._Listener, **_: Any) -> None:
        while not self.should_exit:
            await asyncio.sleep(0.01)

    monkeypatch.setattr(up._Listener, "serve", serve)
    monkeypatch.setattr(dormant, "DORMANT_INTERVAL_SECONDS", 0.01)
    target = sqlite_target(tmp_path)
    with open_store(target.config, migrate_schema=True) as store, socket.socket() as a, socket.socket() as b:
        create_virtual_key(store.engine, team="default", alias="ci")
        with store.engine.begin() as connection:
            connection.execute(update(virtual_key).values(created_at=datetime.now(UTC) - timedelta(days=84)))
        plane = open_data_plane(target.config, store.engine, RequestDigester((b"test-dormant",)))
        serving = asyncio.create_task(up._serve(target.config, store, plane, (), (a, b)))
        async with asyncio.timeout(5):
            while not await asyncio.to_thread(_warned, store.engine):
                await asyncio.sleep(0.01)
        os.kill(os.getpid(), signal.SIGTERM)
        assert await serving == 0


def _warned(engine: Engine) -> bool:
    with engine.connect() as connection:
        return connection.execute(select(virtual_key.c.idle_warned_at)).scalar_one() is not None


GOOGLE_CLOUD_BACKEND_KEEPALIVE_SECONDS = 600


def test_the_listener_keeps_an_idle_connection_open_longer_than_a_load_balancer_does() -> None:
    # A proxy that reuses a connection the Gateway is closing answers 502.
    listener = up._listener(Starlette(), GatewayConfig.model_validate({}))
    assert listener.config.timeout_keep_alive == KEEP_ALIVE_SECONDS > GOOGLE_CLOUD_BACKEND_KEEPALIVE_SECONDS
