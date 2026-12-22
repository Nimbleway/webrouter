"""A failed SQL dependency: shared keeps the replica in rotation, local takes it out, and both recover."""

from __future__ import annotations

import asyncio
import gc
import threading
import time
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from tests.gateway.observability.conftest import Clock, Inner, Switch, call
from web_router_gateway.observability import Dependency, Readiness, sql_dependency, with_probes
from web_router_gateway.storage.engine import create_store_engine


def _ready(*dependencies: Dependency, clock: Clock | None = None, timeout: float | None = None) -> Readiness:
    readiness = Readiness(dependencies, clock=clock or Clock(), **({} if timeout is None else {"timeout": timeout}))
    readiness.mark_ready()
    return readiness


async def test_shared_outage_keeps_the_replica_ready_and_degraded() -> None:
    switch = Switch(up=False)
    reply = await call(with_probes(Inner(), _ready(switch.dependency(shared=True))), "/readyz")
    assert (reply.status, reply.json()) == (200, {"status": "degraded"})


async def test_local_outage_takes_the_replica_out() -> None:
    switch = Switch(up=False)
    reply = await call(with_probes(Inner(), _ready(switch.dependency(shared=False))), "/readyz")
    assert (reply.status, reply.json()) == (503, {"status": "unavailable"})


async def test_local_outage_wins_over_a_shared_one() -> None:
    local, shared = Switch(up=False), Switch(up=False)
    readiness = _ready(local.dependency("disk", shared=False), shared.dependency("database"))
    assert await readiness.status() == (503, "unavailable")


async def test_readiness_recovers_without_a_restart() -> None:
    clock, switch = Clock(), Switch(up=False)
    readiness = _ready(switch.dependency(shared=False), clock=clock)
    assert await readiness.status() == (503, "unavailable")
    switch.up = True
    assert await readiness.status() == (503, "unavailable")  # still inside the cache window
    clock.now += 1.0
    assert await readiness.status() == (200, "ready")


async def test_probes_within_the_window_share_one_check() -> None:
    switch = Switch()
    readiness = _ready(switch.dependency())
    await asyncio.gather(*(readiness.status() for _ in range(5)))
    assert switch.runs == 1


async def test_a_hung_check_times_out_and_is_never_started_twice() -> None:
    clock, gate = Clock(), threading.Event()
    switch = Switch(gate=gate)
    readiness = _ready(switch.dependency(shared=False), clock=clock, timeout=0.05)
    assert await readiness.status() == (503, "unavailable")
    clock.now += 5
    assert await readiness.status() == (503, "unavailable")
    assert switch.runs == 1
    gate.set()
    await asyncio.sleep(0.05)
    clock.now += 5
    assert await readiness.status() == (200, "ready")
    assert [(name, reason.value) for name, reason in readiness.failures] == [("database", "timeout")]


async def test_failures_are_typed_words_never_the_driver_message() -> None:
    readiness = _ready(Switch(up=False).dependency())
    states = await readiness.refresh()
    assert [(state.name, state.up, state.failure) for state in states] == [("database", False, "error")]
    assert readiness.failures == {("database", "error"): 1}


async def test_real_sqlite_database(tmp_path: Path) -> None:
    engine = create_store_engine(make_url(f"sqlite:///{tmp_path / 'gateway.db'}"))
    try:
        engine.connect().close()  # the store opens its file before the replica is marked ready
        dependency = sql_dependency(engine, engine.url)
        assert dependency.shared is False
        assert await _ready(dependency).status() == (200, "ready")
    finally:
        engine.dispose()


async def test_sqlite_that_cannot_open_is_a_local_failure(tmp_path: Path) -> None:
    engine = create_store_engine(make_url(f"sqlite:///{tmp_path / 'missing' / 'gateway.db'}"))
    try:
        assert await _ready(sql_dependency(engine, engine.url)).status() == (503, "unavailable")
    finally:
        engine.dispose()


async def test_unreachable_postgresql_is_a_shared_failure() -> None:
    # Port 9 (discard) on loopback refuses at once on any test machine.
    engine = create_store_engine(make_url("postgresql+pg8000://gateway:pw@127.0.0.1:9/gateway"))
    try:
        dependency = sql_dependency(engine, engine.url)
        assert dependency.shared is True
        assert await _ready(dependency).status() == (200, "degraded")
    finally:
        engine.dispose()


async def test_a_hung_shared_database_answers_degraded_inside_a_probe_timeout() -> None:
    gate = threading.Event()
    readiness = _ready(Switch(gate=gate).dependency(shared=True))
    started = time.monotonic()
    replies = await asyncio.gather(*(call(with_probes(Inner(), readiness), "/readyz") for _ in range(3)))
    gate.set()
    assert time.monotonic() - started < 1.0  # the default probe timeout of common orchestrators
    assert {(reply.status, reply.json()["status"]) for reply in replies} == {(200, "degraded")}


async def test_a_drain_during_a_check_answers_draining() -> None:
    gate = threading.Event()
    readiness = _ready(Switch(gate=gate).dependency())
    probe = asyncio.ensure_future(readiness.status())
    await asyncio.sleep(0.01)
    readiness.drain()
    gate.set()
    assert await probe == (503, "draining")


async def test_a_deleted_sqlite_file_is_not_recreated(tmp_path: Path) -> None:
    path = tmp_path / "gateway.db"
    engine = create_store_engine(make_url(f"sqlite:///{path}"))
    try:
        assert await _ready(sql_dependency(engine, engine.url)).status() == (503, "unavailable")
        assert not path.exists()
    finally:
        engine.dispose()


async def test_a_hung_check_runs_on_a_daemon_thread_so_it_never_blocks_exit() -> None:
    release = threading.Event()
    daemon: list[bool] = []

    def hang() -> None:
        daemon.append(threading.current_thread().daemon)
        release.wait(5)

    assert await _ready(Dependency("database", hang, shared=True), timeout=0.05).status() == (200, "degraded")
    release.set()
    assert daemon == [True]


def test_a_check_that_ends_after_its_loop_closed_raises_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    threads: list[threading.Thread] = []
    errors: list[object] = []
    monkeypatch.setattr(threading, "excepthook", lambda args: errors.append(args.exc_value))

    def hang() -> None:
        threads.append(threading.current_thread())
        release.wait(5)

    asyncio.run(_ready(Dependency("database", hang, shared=True), timeout=0.05).status())
    release.set()
    threads[0].join(5)
    assert errors == []


async def test_a_check_that_fails_after_its_probe_gave_up_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    release, threads = threading.Event(), []

    def late_failure() -> None:
        threads.append(threading.current_thread())
        release.wait(5)
        raise OSError("database went away")

    readiness = _ready(Dependency("database", late_failure, shared=True), timeout=0.05)
    assert await readiness.status() == (200, "degraded")
    release.set()
    await asyncio.to_thread(threads[0].join, 5)
    await asyncio.sleep(0)  # the loop settles the late failure
    readiness._running.clear()
    gc.collect()
    assert "never retrieved" not in caplog.text
