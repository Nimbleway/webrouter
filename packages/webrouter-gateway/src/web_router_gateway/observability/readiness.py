"""What ``/readyz`` answers: this replica's phase, and the dependencies it checks.

A replica is ``starting`` until its owner calls :meth:`Readiness.mark_ready`, once the store is open and its
schema accepted; ``draining`` from :meth:`Readiness.drain` on (SIGTERM or a drain request) until it exits.
Both answer 503, so a load balancer stops sending it work.

Between the two, the answer depends on who a failed dependency is shared with. A *local* one (an SQLite
file on this replica's disk) means this replica cannot serve: 503 ``unavailable``. A *shared* one
(PostgreSQL every replica uses) fails for every replica at once, and taking them all out of rotation would
turn the Gateway's typed 503 errors (``budget_store_unavailable``, ``not_ready``) into a load balancer's
blank 502s, so the replica stays in rotation and answers 200 ``degraded``; the
``webrouter_gateway_dependency_up`` gauge reports the outage. Readiness comes back without a restart as soon
as a check passes again.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import partial

from web_router_gateway.observability.constants import (
    CHECK_CACHE_SECONDS,
    CHECK_TIMEOUT_SECONDS,
    STATUS_DEGRADED,
    STATUS_DRAINING,
    STATUS_READY,
    STATUS_STARTING,
    STATUS_UNAVAILABLE,
)

OK = 200
UNAVAILABLE = 503


class Phase(StrEnum):
    STARTING = "starting"
    READY = "ready"
    DRAINING = "draining"


class Failure(StrEnum):
    """Why a dependency check failed: a fixed word, never the driver's message, which may hold a URL."""

    TIMEOUT = "timeout"
    ERROR = "error"


@dataclass(frozen=True)
class Dependency:
    """A blocking check, run off the event loop, that raises when ``name`` cannot be used."""

    name: str
    check: Callable[[], None]
    shared: bool


@dataclass(frozen=True)
class DependencyState:
    name: str
    shared: bool
    failure: Failure | None = None

    @property
    def up(self) -> bool:
        return self.failure is None


class Readiness:
    """One per process, shared by every listener and by the metrics collector."""

    def __init__(
        self,
        dependencies: Sequence[Dependency] = (),
        *,
        timeout: float = CHECK_TIMEOUT_SECONDS,
        cache_seconds: float = CHECK_CACHE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.phase = Phase.STARTING
        self.dependencies = tuple(dependencies)
        self.timeout = timeout
        self.cache_seconds = cache_seconds
        self.clock = clock
        self.states: tuple[DependencyState, ...] = ()
        self.checked_at: float | None = None
        self.failures: dict[tuple[str, Failure], int] = {}
        self._lock = asyncio.Lock()
        self._running: dict[str, asyncio.Future[None]] = {}

    def mark_ready(self) -> None:
        """Initialization and schema validation are done. Draining is final: this never undoes it."""
        if self.phase is Phase.STARTING:
            self.phase = Phase.READY

    @property
    def draining(self) -> bool:
        return self.phase is Phase.DRAINING

    def drain(self) -> None:
        """Stop taking work; safe to call again (preStop, then SIGTERM)."""
        self.phase = Phase.DRAINING

    async def status(self) -> tuple[int, str]:
        """The HTTP status and the one word ``/readyz`` answers."""
        if self.draining:
            return UNAVAILABLE, STATUS_DRAINING
        if self.phase is Phase.STARTING:
            return UNAVAILABLE, STATUS_STARTING
        states = await self.refresh()
        if self.draining:  # a drain that began while the check ran
            return UNAVAILABLE, STATUS_DRAINING
        if any(not state.up and not state.shared for state in states):
            return UNAVAILABLE, STATUS_UNAVAILABLE
        if any(not state.up for state in states):
            return OK, STATUS_DEGRADED
        return OK, STATUS_READY

    async def refresh(self) -> tuple[DependencyState, ...]:
        """Every dependency's state, checked at most once per ``cache_seconds`` however many probes ask."""
        async with self._lock:
            now = self.clock()
            if self.checked_at is None or now - self.checked_at >= self.cache_seconds:
                self.states = tuple(await asyncio.gather(*(self._check(dep) for dep in self.dependencies)))
                self.checked_at = self.clock()
            return self.states

    async def _check(self, dependency: Dependency) -> DependencyState:
        # A check still running from an earlier probe is waited on, never started twice, so a hung
        # database cannot pile up one blocked thread per probe.
        running = self._running.get(dependency.name)
        if running is None or running.done():
            running = _in_daemon_thread(dependency.check)
            running.add_done_callback(_consume)
            self._running[dependency.name] = running
        failure: Failure | None = None
        try:
            await asyncio.wait_for(asyncio.shield(running), self.timeout)
        except TimeoutError:
            failure = Failure.TIMEOUT
        except Exception:
            failure = Failure.ERROR
        if failure is not None:
            key = (dependency.name, failure)
            self.failures[key] = self.failures.get(key, 0) + 1
        return DependencyState(dependency.name, dependency.shared, failure)


def _in_daemon_thread(check: Callable[[], None]) -> asyncio.Future[None]:
    """Run ``check`` on its own daemon thread, so a check that hangs never holds up the process's exit."""
    loop = asyncio.get_running_loop()
    future: asyncio.Future[None] = loop.create_future()

    def run() -> None:
        try:
            check()
        except BaseException as exc:
            outcome = partial(_settle, future, exc)
        else:
            outcome = partial(_settle, future, None)
        with contextlib.suppress(RuntimeError):  # the loop closed while the check hung
            loop.call_soon_threadsafe(outcome)

    threading.Thread(target=run, name="readiness-check", daemon=True).start()
    return future


def _settle(future: asyncio.Future[None], error: BaseException | None) -> None:
    if error is None:
        future.set_result(None)
    else:
        future.set_exception(error)


def _consume(future: asyncio.Future[None]) -> None:
    """Read a late check's outcome, so one that ends after its probe gave up logs no warning."""
    if not future.cancelled():
        future.exception()
