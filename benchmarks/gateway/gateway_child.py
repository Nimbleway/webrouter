"""``webrouter-gateway up`` over the fake vendor, timing the budget ledger from outside it.

Run by :mod:`.gateway_process`, never by hand. Nothing in the Gateway changes: its reserve and settle functions are
wrapped, and its engine reports each statement and commit. Per call it records, for the reserve and settle together:

- ``sql_ms``: time inside the database driver, lock waits and commits included.
- ``ledger_ms``: the two functions start to end, so also the wait for a pooled connection and the Python between.
"""

from __future__ import annotations

import json
import os
import signal
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from benchmarks.gateway.timing import Histogram
from sqlalchemy import Engine, event
from tests.fixtures.fake_provider import Call, FakeVendor, Ledger

from web_router_gateway.cli import main
from web_router_gateway.execution import dispatch, pipeline
from web_router_gateway.server import up

BACKEND = "vendor-a"
OUT, TIMED = "GW_LOAD_OUT", "GW_LOAD_TIMED"


class _Forgetful(Ledger):
    """Books every call and keeps none, so the vendor's own memory never looks like the Gateway's."""

    def book(self, *args: Any) -> Call:
        call = replace(super().book(*args), attempt_id=f"att-{uuid.uuid4().hex}")
        self._calls.clear()
        return call


def instant_vendor() -> FakeVendor:
    """A vendor that answers every call at once."""
    vendor = FakeVendor()
    vendor.ledger = _Forgetful()
    return vendor


class _Timings:
    def __init__(self) -> None:
        self._mine = threading.local()  # one thread runs one reserve or settle start to end
        self.reset()

    def reset(self) -> None:
        """Forget the warm-up."""
        self._reserved: dict[str, tuple[float, float]] = {}
        self._sql, self._ledger, self._cpu = Histogram(), Histogram(), time.process_time()

    def write(self, path: Path) -> None:
        found = {"sql_ms": self._sql.buckets(), "ledger_ms": self._ledger.buckets()}
        path.write_text(json.dumps({**found, "gateway_cpu_s": round(time.process_time() - self._cpu, 1)}))

    def wrap(self, function: Callable[..., Any], id_at: int, *, last: bool) -> Callable[..., Any]:
        """``function``, timed under the request id it takes as argument ``id_at``; the ``last`` one ends the pair."""

        def timed(*args: Any) -> Any:
            self._mine.sql, started = 0.0, time.perf_counter()
            result = function(*args)  # a refusal raises, and is no pair
            spent = (self._mine.sql, (time.perf_counter() - started) * 1000)
            if not last:
                self._reserved[args[id_at]] = spent
            elif (first := self._reserved.pop(args[id_at], None)) is not None:
                self._sql.add(first[0] + spent[0])
                self._ledger.add(first[1] + spent[1])
            return result

        return timed

    def hook(self, engine: Engine) -> None:
        """Add each statement's and commit's time to the reserve or settle its thread is running."""

        def before(*_: Any) -> None:
            self._mine.started = time.perf_counter()

        def after(*_: Any) -> None:
            self._mine.sql = getattr(self._mine, "sql", 0.0) + (time.perf_counter() - self._mine.started) * 1000

        commit = engine.dialect.do_commit

        def timed_commit(connection: Any) -> None:  # SQLAlchemy's own commit event fires before the commit runs
            before()
            commit(connection)
            after()

        event.listen(engine, "before_cursor_execute", before)
        event.listen(engine, "after_cursor_execute", after)
        engine.dialect.do_commit = timed_commit  # type: ignore[method-assign]


def _install(timings: _Timings) -> None:
    open_store = up.open_store

    def opened(*args: Any, **kwargs: Any) -> Any:
        store = open_store(*args, **kwargs)
        timings.hook(store.engine)
        return store

    up.open_store = opened  # type: ignore[attr-defined]
    pipeline.reserve_hold = timings.wrap(pipeline.reserve_hold, 3, last=False)  # type: ignore[attr-defined]
    dispatch.settle_call = timings.wrap(dispatch.settle_call, 2, last=True)  # type: ignore[attr-defined]


if __name__ == "__main__":
    timings = _Timings()
    if os.environ[TIMED] == "1":
        _install(timings)
    signal.signal(signal.SIGUSR1, lambda *_: timings.reset())
    with instant_vendor().installed(BACKEND):
        code = main()
    timings.write(Path(os.environ[OUT]))
    raise SystemExit(code)
