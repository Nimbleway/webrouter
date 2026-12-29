"""The PostgreSQL check runs on its own connection: a busy pool or a dead connection never holds it."""

from __future__ import annotations

import asyncio
import socket
import struct
import threading
from collections.abc import Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from tests.gateway.observability.conftest import Clock
from web_router_gateway.observability import Readiness, sql_dependency
from web_router_gateway.storage.engine import create_store_engine
from web_router_gateway.storage.url import normalize

SSL_REQUEST = struct.pack("!ii", 8, 80877103)  # what a client sends first to ask for TLS
POOL_LIMIT = 15  # SQLAlchemy's default pool: 5 connections and 10 more on overflow


def _ready(readiness: Readiness) -> Readiness:
    readiness.mark_ready()
    return readiness


@pytest.fixture
def silent_server() -> Iterator[tuple[int, list[socket.socket]]]:
    """A port that accepts connections and never answers, like a database behind a dropped network."""
    listener = socket.create_server(("127.0.0.1", 0))
    accepted: list[socket.socket] = []

    def accept() -> None:
        while True:
            try:
                accepted.append(listener.accept()[0])
            except OSError:
                return

    threading.Thread(target=accept, daemon=True).start()
    yield listener.getsockname()[1], accepted
    listener.close()
    for connection in accepted:
        connection.close()


async def test_a_healthy_postgresql_reads_ready(postgres_url: str) -> None:
    engine = create_store_engine(normalize(postgres_url))
    try:
        assert await _ready(Readiness([sql_dependency(engine, engine.url)])).status() == (200, "ready")
    finally:
        engine.dispose()


async def test_an_exhausted_pool_still_reads_ready_and_the_check_keeps_no_connection(postgres_url: str) -> None:
    engine = create_store_engine(normalize(postgres_url))
    held = [engine.connect() for _ in range(POOL_LIMIT)]
    count = text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()")
    try:
        before = held[0].execute(count).scalar()
        held[0].commit()  # pg_stat_activity is a snapshot per transaction
        assert await _ready(Readiness([sql_dependency(engine, engine.url)])).status() == (200, "ready")
        assert held[0].execute(count).scalar() == before
    finally:
        for connection in held:
            connection.close()
        engine.dispose()


async def test_the_check_after_a_timed_out_one_opens_a_new_connection(
    silent_server: tuple[int, list[socket.socket]],
) -> None:
    port, accepted = silent_server
    engine = create_store_engine(make_url(f"postgresql+pg8000://gateway:pw@127.0.0.1:{port}/gateway"))
    clock = Clock()
    readiness = _ready(Readiness([sql_dependency(engine, engine.url)], clock=clock))
    try:
        assert await readiness.status() == (200, "degraded")
        await asyncio.sleep(0.5)  # the first check's socket gives up
        clock.now += 5
        assert await readiness.status() == (200, "degraded")
        assert len(accepted) == 2
    finally:
        engine.dispose()


def _refuse_tls(listener: socket.socket, after: list[bytes]) -> None:
    """Answer a client's TLS request with "no", and keep what it sends next: nothing if it gave up."""
    connection = listener.accept()[0]
    with connection:
        connection.settimeout(1)
        if connection.recv(len(SSL_REQUEST)) == SSL_REQUEST:
            connection.sendall(b"N")
        after.append(connection.recv(64))


async def test_the_check_keeps_the_store_sslmode() -> None:
    listener, after = socket.create_server(("127.0.0.1", 0)), []
    url = make_url(f"postgresql+pg8000://gateway:pw@127.0.0.1:{listener.getsockname()[1]}/gateway?sslmode=require")
    engine = create_store_engine(url)
    server = threading.Thread(target=_refuse_tls, args=(listener, after), daemon=True)
    server.start()
    try:
        assert await _ready(Readiness([sql_dependency(engine, url)])).status() == (200, "degraded")
        server.join(1)
        assert after == [b""]  # required TLS: refused, so the check sent no password in clear
    finally:
        listener.close()
        engine.dispose()
