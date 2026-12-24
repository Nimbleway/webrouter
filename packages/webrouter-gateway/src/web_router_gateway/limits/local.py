"""Permits counted in this process's memory, for a single-node Gateway on one event loop.

Concurrency counts permits in flight; a caller at the cap waits up to ``wait`` seconds for one to
come back. ``rpm`` counts calls started in the last 60 seconds: :meth:`check` refuses a call already
over a rate before it waits, and :meth:`start` checks every rate again, then counts the call in each,
saying when the oldest start leaves the window if one is full. Nothing between a check and its count
awaits, so two callers cannot both take the last slot or the last start, and giving a permit back
never awaits, so a cancelled caller cannot leave one behind.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from web_router_gateway.config.schema_limits import Limit
from web_router_gateway.limits.errors import LimitCode, LimitError
from web_router_gateway.limits.store import Permit, Scope

WINDOW_SECONDS = 60.0
# A concurrency refusal has no known end; a second is a fair guess at when a call may finish.
CONCURRENCY_RETRY_SECONDS = 1.0


@dataclass
class _Counter:
    in_flight: int = 0
    starts: deque[float] = field(default_factory=deque)
    waiters: set[asyncio.Future[None]] = field(default_factory=set)


class LocalPermitStore:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        # Only scopes with something in flight, waiting or in the rate window are kept.
        self._counters: dict[str, _Counter] = {}
        self._swept = clock()

    def check(self, scopes: Sequence[tuple[Scope, Limit]]) -> None:
        """Refuse a call that one of its rates would refuse now, before it waits for any slot.

        Raises:
            LimitError: a scope already started ``rpm`` calls in the last minute.
        """
        self._sweep()
        for scope, limit in scopes:
            counter = self._counters.get(scope.id)
            if counter is not None:
                self._check_rate(scope, counter, limit.rpm)

    async def acquire(self, scope: Scope, limit: Limit, wait: float) -> Permit:
        """A concurrency slot in ``scope``, waiting up to ``wait`` seconds for one to come free.

        Raises:
            LimitError: no slot came free in time.
        """
        self._sweep()
        counter = self._counters.setdefault(scope.id, _Counter())
        try:
            await self._slot(scope, counter, limit.max_concurrency, wait)
        except BaseException:  # refused, timed out or cancelled: nothing was counted
            self._forget_if_idle(scope.id, counter)
            raise
        counter.in_flight += 1
        return Permit(scope, limit.rpm)

    def start(self, permits: Sequence[Permit]) -> None:
        """Count the call in the rate of every permit it holds, or in none of them.

        Raises:
            LimitError: one of the rates filled since :meth:`check`; nothing was counted.
        """
        rated = [(permit, self._counters[permit.scope.id]) for permit in permits if permit.rpm is not None]
        for permit, counter in rated:
            self._check_rate(permit.scope, counter, permit.rpm)
        now = self._clock()
        for _, counter in rated:
            counter.starts.append(now)

    def release(self, permit: Permit) -> None:
        """Give the slot back the first time; the call's start, if any, still counts toward the rate."""
        if permit.released:
            return
        permit.released = True
        counter = self._counters[permit.scope.id]
        counter.in_flight -= 1
        for waiter in counter.waiters:  # every waiter looks again; those still over the cap wait on
            if not waiter.done():
                waiter.set_result(None)
        self._forget_if_idle(permit.scope.id, counter)

    async def _slot(self, scope: Scope, counter: _Counter, cap: int | None, wait: float) -> None:
        if cap is None:
            return
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait
        while counter.in_flight >= cap:
            left = deadline - loop.time()
            if left <= 0:
                code = LimitCode.LANE_SATURATED if scope.kind == "lane" else LimitCode.CONCURRENCY_LIMITED
                raise LimitError(code, scope.kind, CONCURRENCY_RETRY_SECONDS)
            waiter: asyncio.Future[None] = loop.create_future()
            counter.waiters.add(waiter)
            try:
                # Not wait_for: on Python 3.11 it can swallow a cancel that lands just after the wake.
                async with asyncio.timeout(left):
                    await waiter
            except TimeoutError:
                pass  # the loop looks once more: a slot freed right at the deadline is still taken
            finally:
                counter.waiters.discard(waiter)

    def _check_rate(self, scope: Scope, counter: _Counter, rpm: int | None) -> None:
        if rpm is None:
            return
        now = self._clock()
        self._expire(counter, now)
        if len(counter.starts) >= rpm:
            retry = counter.starts[0] + WINDOW_SECONDS - now
            raise LimitError(LimitCode.RATE_LIMITED, scope.kind, retry)

    def _sweep(self) -> None:
        """Once a window, forget scopes whose starts all expired, though nothing touched them since."""
        if self._clock() - self._swept < WINDOW_SECONDS:
            return
        self._swept = self._clock()
        for scope_id, counter in list(self._counters.items()):
            self._forget_if_idle(scope_id, counter)

    def _forget_if_idle(self, scope_id: str, counter: _Counter) -> None:
        self._expire(counter, self._clock())
        idle = not (counter.in_flight or counter.waiters or counter.starts)
        if idle:
            del self._counters[scope_id]

    @staticmethod
    def _expire(counter: _Counter, now: float) -> None:
        while counter.starts and counter.starts[0] <= now - WINDOW_SECONDS:
            counter.starts.popleft()
