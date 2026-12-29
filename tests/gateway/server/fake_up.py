"""``webrouter-gateway up`` in a process of its own, with the fake vendor serving ``vendor-a`` and ``vendor-b``.

``python -m tests.gateway.server.fake_up [up arguments]``. A search for :data:`SLOW` takes :data:`SLOW_SECONDS`, so a
test can stop the Gateway while it runs; :data:`GRACE_VARIABLE`, when set, shortens how long a stop waits for it, so
the call is cut off, and :data:`SETTLE_VARIABLE` how long ``up`` then waits for it to settle. With
:data:`STALL_VARIABLE` set, a call's hold lands only after the stop cancels the call, once the listeners have stopped.
The file :data:`STARTED_VARIABLE` names is created once a call is in flight, and says :data:`ANSWERED` once the
vendor has answered it. Each router whose close finishes adds a line to the file :data:`CLOSED_VARIABLE` names:
whether it closed on the loop that served the calls, then the budget holds' states when the close began. With
:data:`GATE_VARIABLE` set, each recovery pass waits for the file it names to exist; with :data:`PASSED_VARIABLE` set,
each pass creates the file it names once it ends. :data:`STOP_VARIABLE`, when set, shortens how long a stop waits
for a background job. The vendor's keys come from the environment variables gateway.yaml
names.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider.ledger import Call
from tests.fixtures.fake_provider.vendor import Accept
from tests.gateway.isolation.accounts import CHAIN, auto_tries_chain
from web_router import AsyncWebRouter
from web_router_gateway import periodic
from web_router_gateway.cli import main
from web_router_gateway.config import GatewayConfig
from web_router_gateway.execution import pipeline
from web_router_gateway.server import recovery, up
from web_router_gateway.storage.url import database_url, sqlite_path

SLOW, SLOW_SECONDS = "slow", 2.0
CLOSED_VARIABLE, ANSWERED, CLOSE_SECONDS = "GW_TEST_CLOSED", "answered", 0.05
GRACE_VARIABLE, SETTLE_VARIABLE = "GW_TEST_GRACE_SECONDS", "GW_TEST_SETTLE_SECONDS"
STALL_VARIABLE, STARTED_VARIABLE, GATE_VARIABLE = "GW_TEST_STALL", "GW_TEST_STARTED", "GW_TEST_RECOVERY_GATE"
PASSED_VARIABLE, STOP_VARIABLE = "GW_TEST_RECOVERY_PASSED", "GW_TEST_STOP_SECONDS"
LAND_SECONDS = 0.5
KEYS = {name: f"test-up-{name}" for name in CHAIN}
"""The made-up key each backend holds, by the variable gateway.yaml reads it from."""


class _SlowVendor(FakeVendor):
    async def aserve(
        self, provider: str, method: str, api_key: str | None, subject: str, accept: Accept = None
    ) -> Call:
        if subject == SLOW:
            _started()
            self.script(provider, method, Step.ok(delay_s=SLOW_SECONDS))
        served = await super().aserve(provider, method, api_key, subject, accept)
        if subject == SLOW:
            Path(os.environ[STARTED_VARIABLE]).write_text(ANSWERED, encoding="utf-8")
        return served


_aclose, _serve, _serving = AsyncWebRouter.aclose, up._serve, list[asyncio.AbstractEventLoop]()
_reserve, _release_after, _recover = pipeline.reserve_hold, pipeline.Executor._release_after, recovery._recover
_cut_off = threading.Event()


def _started() -> None:
    Path(os.environ[STARTED_VARIABLE]).touch()


def _stalled(*args: Any) -> None:
    _started()
    _cut_off.wait(timeout=SLOW_SECONDS * 5)
    time.sleep(LAND_SECONDS)
    _reserve(*args)


async def _noting_cut_off(self: pipeline.Executor, reserving: Any, request_id: str) -> None:
    _cut_off.set()
    await _release_after(self, reserving, request_id)


async def _noting_loop(*args: Any) -> int:
    _serving[:] = [asyncio.get_running_loop()]
    return await _serve(*args)


def _watched(*args: Any) -> int:
    while GATE_VARIABLE in os.environ and not Path(os.environ[GATE_VARIABLE]).exists():
        time.sleep(0.05)
    recovered = _recover(*args)
    if PASSED_VARIABLE in os.environ:
        Path(os.environ[PASSED_VARIABLE]).touch()
    return recovered


async def _noting_close(self: AsyncWebRouter) -> None:
    database = sqlite_path(database_url(GatewayConfig(data_dir=os.environ["WEB_ROUTER_GATEWAY_DATA_DIR"])))
    with contextlib.closing(sqlite3.connect(database)) as connection:
        states = ",".join(row[0] for row in connection.execute("SELECT state FROM budget_reservations"))
    await asyncio.sleep(CLOSE_SECONDS)  # a client's close takes a moment, so one nobody waits for is cut short
    await _aclose(self)
    with Path(os.environ[CLOSED_VARIABLE]).open("a", encoding="utf-8") as closed:
        closed.write(f"{_serving == [asyncio.get_running_loop()]} {states}\n")


if __name__ == "__main__":
    AsyncWebRouter.aclose = _noting_close  # type: ignore[method-assign]
    up._serve = _noting_loop  # type: ignore[assignment]
    if GRACE_VARIABLE in os.environ:
        up.GRACEFUL_SHUTDOWN_SECONDS = float(os.environ[GRACE_VARIABLE])  # type: ignore[assignment]
    if SETTLE_VARIABLE in os.environ:
        up.CUT_OFF_SETTLE_SECONDS = float(os.environ[SETTLE_VARIABLE])  # type: ignore[attr-defined]
    if STOP_VARIABLE in os.environ:
        periodic.STOP_SECONDS = float(os.environ[STOP_VARIABLE])
    recovery._recover = _watched  # type: ignore[assignment]
    if STALL_VARIABLE in os.environ:
        pipeline.reserve_hold = _stalled  # type: ignore[attr-defined,assignment]
        pipeline.Executor._release_after = _noting_cut_off  # type: ignore[method-assign]
    auto_tries_chain(setattr)
    vendor = _SlowVendor({key: "up" for key in KEYS.values()})
    with vendor.installed(*CHAIN):
        raise SystemExit(main())
