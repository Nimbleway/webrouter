"""``up`` charges the holds a killed process left behind, without holding up its start, and goes on when its store
fails."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError

from tests.gateway.server.conftest import Up, _launch, _search, _try, _wait_for
from tests.gateway.server.fake_up import GATE_VARIABLE, PASSED_VARIABLE, SLOW, STARTED_VARIABLE
from tests.gateway.server.test_up import STARTUP_SECONDS, _wait_ready
from web_router_gateway.budgets import ORPHAN_GRACE_SECONDS
from web_router_gateway.config import GatewayConfig
from web_router_gateway.server import recovery
from web_router_gateway.storage.models import budget_reservations as holds
from web_router_gateway.storage.models import spend_events
from web_router_gateway.storage.store import open_store

RESTARTS = 2


def _store(env: dict[str, str]) -> Any:
    return open_store(GatewayConfig(data_dir=env["WEB_ROUTER_GATEWAY_DATA_DIR"]))


def _kill_mid_call(env: dict[str, str], process: Any, token: str) -> None:
    call = threading.Thread(target=lambda: _try(lambda: _search(env, token, SLOW)), daemon=True)
    call.start()
    _wait_for(Path(env[STARTED_VARIABLE]))
    process.kill()
    process.communicate()


@pytest.mark.parametrize(
    ("expired", "after"), [(True, ("settled", True, 1)), (False, ("held", False, 0))], ids=["expired", "not-expired"]
)
def test_a_restart_charges_a_killed_calls_expired_hold_once(
    running: Up, tmp_path: Path, expired: bool, after: tuple[str, bool, int]
) -> None:
    env, process, token = running
    _kill_mid_call(env, process, token)
    if expired:  # as if the hold's life and the grace had passed while the Gateway was down
        with _store(env) as store, store.engine.begin() as connection:
            connection.execute(update(holds).values(expires_at=int(time.time()) - ORPHAN_GRACE_SECONDS - 1))
    passed = tmp_path / "passed"
    for _ in range(RESTARTS):
        passed.unlink(missing_ok=True)
        with _up({**env, PASSED_VARIABLE: str(passed)}, tmp_path) as restarted:
            _wait_ready(env, restarted)
            _wait_for(passed)  # the first pass runs in the background
            restarted.send_signal(signal.SIGTERM)
            assert restarted.wait(timeout=STARTUP_SECONDS) == 0
    with _store(env) as store, store.engine.connect() as connection:
        state, assumed = connection.execute(select(holds.c.state, holds.c.assumed)).one()
        charges = connection.execute(select(spend_events.c.assumed)).scalars().all()
    assert (state, assumed, len(charges)) == after and all(charges)


@contextlib.contextmanager
def _up(env: dict[str, str], tmp_path: Path, gate: Path | None = None) -> Iterator[subprocess.Popen[str]]:
    """Run ``up``; on the way out, open ``gate`` and kill the process if a failed test left it running."""
    process = _launch(env, tmp_path / "gateway.yaml")
    try:
        yield process
    finally:
        if gate is not None:
            gate.touch()
        if process.poll() is None:
            process.kill()
            process.communicate()


def test_up_serves_and_is_ready_while_a_recovery_pass_is_still_running(running: Up, tmp_path: Path) -> None:
    env, process, _token = running
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=STARTUP_SECONDS) == 0
    gate = tmp_path / "gate"
    with _up({**env, GATE_VARIABLE: str(gate)}, tmp_path, gate) as restarted:
        _wait_ready(env, restarted)
        ready = httpx.get(f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_ADMIN_PORT']}/readyz")
        gate.touch()  # lets the pass end, so the stop is not held up by it
        restarted.send_signal(signal.SIGTERM)
        assert (ready.status_code, restarted.wait(timeout=STARTUP_SECONDS)) == (200, 0)


async def test_a_failing_store_is_logged_and_tried_again_at_the_next_interval(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    tries: list[object] = []

    class Down:
        def connect(self) -> Any:
            tries.append(self)
            raise OperationalError("select", {}, Exception("store down"))

    monkeypatch.setattr(recovery, "RECOVERY_INTERVAL_SECONDS", 0.01)
    with caplog.at_level(logging.WARNING, logger=recovery.__name__):
        recovering = asyncio.create_task(recovery.recover_every_interval(Down()))  # type: ignore[arg-type]
        async with asyncio.timeout(5):
            while len(tries) < 2:  # the pass at start, then the one after an interval
                await asyncio.sleep(0.01)
    recovering.cancel()
    assert "could not recover abandoned budget holds" in caplog.text
