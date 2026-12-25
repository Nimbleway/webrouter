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
"""How many more calls may be open at the end of a held run than halfway: this share of its calls, or one if more."""


class Load(NamedTuple):
    rate: float
    seconds: float
    in_flight: int


async def drive(call: Call, load: Load) -> dict[str, Any]:
    """Send ``load`` through ``call`` and wait for every answer; returns the row of what came back.

    An error ``call`` does not turn into an outcome ends the run, so no call goes missing from the row.
    """
    latency, late, outcomes = Histogram(), Histogram(), Counter[str]()
    due_calls, waiting, unsent, in_time, halfway = round(load.rate * load.seconds), 0, 0, 0, 0
    start = time.perf_counter()
    end = start + load.seconds

    async def one(n: int, due: float) -> None:
        nonlocal in_time, waiting
        late.add((time.perf_counter() - due) * 1000)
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
        "sent_late_ms": late.summary(),
    }
    return {**row, "held": held(row)}


def held(row: dict[str, Any]) -> bool:
    """Whether the server kept up: nothing unsent, only answers, and no queue that grew."""
    return bool(
        row["open_at_end"] - row["open_halfway"] <= max(1, GROWTH_SHARE * row["due"])
        and not row["unsent"]
        and set(row["outcomes"]) == {OK}
    )
