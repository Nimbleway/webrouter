"""Send calls at a fixed rate whatever the answers do, so a slow server shows as latency and not as a lower load.

A call's latency runs from the moment it was due, so time it waited for this sender counts too. Past ``in_flight``
open calls, a due call is counted as unsent instead of joining a queue that only grows.
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Any, NamedTuple

from benchmarks.gateway.timing import Histogram

Call = Callable[[int], Awaitable[str]]
"""Sends call number ``n`` and says how it ended: ``"200"``, another status, or an error's name."""
OK = "200"
GROWTH_SHARE = 0.01
"""How many more calls may be open at the end of a held run than halfway: this share of its calls, at least one and at
most a tenth of the calls that may be open."""


LATE_MS, LATE_FOR = 100, 5
"""A sender this late for this many seconds on end, or for 1% of a run's calls and a second's worth, is the limit."""


class Load(NamedTuple):
    rate: float
    seconds: float
    in_flight: int


class _Punctuality:
    """How late calls go out; ends the run when the sender cannot keep its schedule."""

    def __init__(self, load: Load) -> None:
        self.load, self.late, self.late_calls, self.on_time = load, Histogram(), 0, time.perf_counter()

    def due(self, due: float) -> None:
        now = time.perf_counter()
        if (now - due) * 1000 < LATE_MS:
            self.on_time = now
        elif now - self.on_time > LATE_FOR:
            raise self._sender_limited()

    def sent(self, due: float) -> None:
        behind = (time.perf_counter() - due) * 1000
        self.late.add(behind)
        self.late_calls += behind > LATE_MS

    def summary(self) -> dict[str, float | None]:
        if self.late_calls > self.load.rate * max(1, self.load.seconds / 100):
            raise self._sender_limited()
        return self.late.summary()

    def _sender_limited(self) -> SystemExit:
        late = f"calls went out over {LATE_MS} ms late at {self.load.rate:g}/s"
        return SystemExit(f"sender-limited: {late}; this says nothing about the Gateway")


async def drive(call: Call, load: Load) -> dict[str, Any]:
    """Send ``load`` through ``call`` and wait for every answer; returns the row of what came back.

    An error ``call`` does not turn into an outcome ends the run, so no call goes missing from the row. So does a
    sender that cannot keep its schedule: the row would show its limit as the server's.
    """
    latency, outcomes, sender = Histogram(), Counter[str](), _Punctuality(load)
    due_calls = max(1, round(load.rate * load.seconds))
    waiting = unsent = in_time = halfway = 0
    start = time.perf_counter()
    end = start + load.seconds

    async def one(n: int, due: float) -> None:
        nonlocal in_time, waiting
        sender.sent(due)
        outcome = await call(n)
        done = time.perf_counter()
        waiting -= 1
        outcomes[outcome] += 1
        if outcome == OK:  # a refusal may be much faster than an answer
            latency.add((done - due) * 1000)
            in_time += done <= end

    async with asyncio.TaskGroup() as calls:
        for n in range(due_calls):
            due = start + n / load.rate
            await asyncio.sleep(max(0.0, due - time.perf_counter()))
            sender.due(due)
            if n == due_calls // 2:
                halfway = waiting
            if waiting >= load.in_flight:
                unsent += 1
                continue
            waiting += 1
            calls.create_task(one(n, due))
        await asyncio.sleep(max(0.0, end - time.perf_counter()))
        open_at_end = waiting
    row = {
        **load._asdict(),
        "due": due_calls,
        "unsent": unsent,
        "open_halfway": halfway,
        "open_at_end": open_at_end,
        "outcomes": dict(outcomes),
        "answered_per_s": round(in_time / load.seconds, 1),
        "latency_ms": latency.summary(),
        "sent_late_ms": sender.summary(),
    }
    return {**row, "held": held(row)}


def held(row: dict[str, Any]) -> bool:
    """Whether the server kept up: nothing unsent, only answers, and no queue that grew."""
    return bool(
        row["open_at_end"] - row["open_halfway"] <= max(1, min(GROWTH_SHARE * row["due"], row["in_flight"] / 10))
        and not row["unsent"]
        and set(row["outcomes"]) == {OK}
    )
