"""The load test's fixed-rate sender, and its timings."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest
from benchmarks.gateway.drive import Load, drive, held
from benchmarks.gateway.gateway_child import _Timings
from benchmarks.gateway.timing import Histogram
from sqlalchemy import create_engine, text


def test_a_histogram_reports_each_rank_within_one_percent() -> None:
    timings, elsewhere = Histogram(), Histogram()
    for n in range(1, 1001):
        (timings if n % 4 else elsewhere).add(n / 10)
    timings.merge(json.loads(json.dumps(elsewhere.buckets())))

    found = timings.summary()

    assert found["count"] == 1000
    for name, value in {"p50": 50.0, "p95": 95.0, "p99": 99.0, "max": 100.0}.items():
        assert found[name] == pytest.approx(value, rel=0.01)


async def test_calls_past_the_cap_are_counted_unsent_and_the_rate_is_not_held() -> None:
    async def stuck(n: int) -> str:
        await asyncio.sleep(2)
        return "200"

    row = await drive(stuck, Load(rate=100, seconds=0.2, in_flight=5))

    assert (row["due"], row["unsent"], row["outcomes"]) == (20, 15, {"200": 5})
    assert (row["open_at_end"], row["answered_per_s"], row["held"]) == (5, 0, False)


async def test_a_slow_server_that_keeps_up_has_as_many_calls_open_halfway() -> None:
    async def slow(n: int) -> str:
        await asyncio.sleep(0.5)
        return "200"

    row = await drive(slow, Load(rate=100, seconds=2, in_flight=200))

    assert row["open_halfway"] > 25  # about 50, the calls of half a second


async def test_a_server_slower_than_the_rate_has_not_held_it() -> None:
    one_at_a_time = asyncio.Lock()

    async def limited(n: int) -> str:
        async with one_at_a_time:
            await asyncio.sleep(1 / 80)
        return "200"

    row = await drive(limited, Load(rate=100, seconds=2, in_flight=200))

    assert (row["unsent"], row["held"]) == (0, False)


async def test_a_run_too_short_for_its_rate_still_sends_one_call() -> None:
    async def instant(n: int) -> str:
        return "200"

    row = await drive(instant, Load(rate=0.5, seconds=0.1, in_flight=10))

    assert (row["due"], row["outcomes"], row["held"]) == (1, {"200": 1}, True)


async def test_a_call_that_breaks_ends_the_run_and_is_not_lost() -> None:
    async def broken(n: int) -> str:
        if n == 0:
            raise RuntimeError("not an outcome")
        return "200"

    with pytest.raises(ExceptionGroup) as lost:
        await drive(broken, Load(rate=100, seconds=0.1, in_flight=10))

    assert lost.group_contains(RuntimeError, match="not an outcome")


async def test_latency_counts_the_wait_for_a_busy_sender_and_leaves_out_refusals() -> None:
    async def blocking(n: int) -> str:
        time.sleep(0.02)  # holds the loop, so every later call is sent late
        return "200" if n < 10 else "503"

    row = await drive(blocking, Load(rate=1000, seconds=0.02, in_flight=100))

    assert row["latency_ms"]["count"] == 10
    assert row["latency_ms"]["max"] > 150
    assert row["sent_late_ms"]["max"] > 300


async def test_a_sender_that_falls_behind_stops_the_run_early(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("benchmarks.gateway.drive.LATE_FOR", 0.3)
    sent: list[int] = []

    async def blocking(n: int) -> str:
        sent.append(n)
        time.sleep(0.01)
        return "200"

    with pytest.raises(SystemExit, match="sender-limited"):
        await drive(blocking, Load(rate=200, seconds=2, in_flight=400))

    assert len(sent) < 200  # of 400: it did not wait for the end


async def test_a_run_with_too_many_late_calls_gives_no_row_but_one_slow_call_does() -> None:
    async def run(pauses: set[int]) -> dict[str, Any]:
        async def call(n: int) -> str:
            if n in pauses:
                time.sleep(0.3)
            return "200"

        return await drive(call, Load(rate=100, seconds=2, in_flight=200))

    assert (await run({0}))["held"]
    with pytest.raises(SystemExit, match="sender-limited"):
        await run(set(range(0, 200, 30)))


@pytest.mark.parametrize(
    ("change", "kept"),
    [
        ({}, True),
        ({"open_halfway": 100, "open_at_end": 110}, True),  # slow answers, but no more of them open than before
        ({"open_at_end": 111}, False),
        ({"due": 1_000_000, "open_at_end": 121}, False),  # a long run may not fill up slowly either
        ({"unsent": 1}, False),
        ({"outcomes": {"200": 999, "503": 1}}, False),
    ],
)
def test_a_rate_is_held_when_every_call_is_answered_and_no_queue_grows(change: dict[str, Any], kept: bool) -> None:
    row = {
        "due": 1000,
        "in_flight": 200,
        "unsent": 0,
        "open_halfway": 100,
        "open_at_end": 100,
        "outcomes": {"200": 1000},
    }

    assert held({**row, **change}) is kept


def test_a_pairs_sql_time_includes_its_commits(tmp_path: Path) -> None:
    db, timings = create_engine("sqlite://"), _Timings()
    commit = db.dialect.do_commit

    def slow_commit(connection: Any) -> None:
        time.sleep(0.05)
        commit(connection)

    db.dialect.do_commit = slow_commit  # type: ignore[method-assign]
    timings.hook(db)

    def write(request_id: str) -> None:
        with db.begin() as connection:
            connection.execute(text("SELECT 1"))

    timings.wrap(write, 0, last=False)("a")
    timings.wrap(write, 0, last=True)("a")
    timings.write(tmp_path / "out.json")

    sql = Histogram()
    sql.merge(json.loads((tmp_path / "out.json").read_text())["sql_ms"])
    assert sql.summary()["count"] == 1
    assert (sql.summary()["p50"] or 0) >= 99
