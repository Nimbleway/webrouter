"""The load harness: its refusals to start, and one small run against a real Gateway."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
from pathlib import Path
from typing import Any

import pytest
from benchmarks.gateway import load
from benchmarks.gateway.drive import Load
from benchmarks.gateway.gateway_child import BACKEND, instant_vendor
from benchmarks.gateway.gateway_process import Gateway, Setup
from sqlalchemy import text

from tests.gateway.postgres import engine
from web_router import AsyncWebRouter


@pytest.mark.parametrize(
    "url",
    ["postgresql://db.example.com/x", "postgresql:///x", "postgresql://127.0.0.1/x?host=db.example.com", "sqlite:///x"],
)
def test_only_a_local_postgres_is_accepted(url: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        load.local_url(url)


def test_a_bad_url_is_refused_without_printing_its_password(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        load._args(["--postgres-url", "postgresql://u:hunter2@127.0.0.1:port/x", "--out", "x"])

    assert "hunter2" not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("option", "value", "why"),
    [
        *(("--rate", value, "must be a number above 0") for value in ("0", "nan", "inf")),
        *((option, "0", "must be 1 or more") for option in ("--processes", "--in-flight")),
        *(("--out", value, "must be a new file") for value in (__file__, "/no/such/folder/x")),
    ],
)
def test_an_unusable_option_is_refused(option: str, value: str, why: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        load._args(["--postgres-url", "postgresql://u@127.0.0.1/x", "--out", "x", option, value])

    assert why in capsys.readouterr().err


@pytest.fixture
def folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The test server may run in a container, whose data folder is not on this machine."""
    monkeypatch.setattr(load, "inspect", lambda server: (tmp_path, {"fsync": "on"}))


@pytest.mark.parametrize(
    ("ramped", "seconds", "reason"),
    [((0.0, 1.0), "1", "no rate"), ((5.0, 1e6), "1e9", "enough disk"), ((5.0, 1e12), "1e-6", "enough disk")],
)
@pytest.mark.usefixtures("folder")
def test_runs_that_cannot_work_are_refused_after_the_ramp_is_written(
    ramped: tuple[float, float], seconds: str, reason: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def ramp(*_: object) -> tuple[float, float]:
        return ramped

    monkeypatch.setattr(load, "ramp", ramp)
    out = tmp_path / "load.jsonl"
    with pytest.raises(SystemExit, match=reason):
        load.main(["--postgres-url", "postgresql://u@127.0.0.1/x", "--out", str(out), "--seconds", seconds])

    assert json.loads(out.read_text())["highest_held"] == ramped[0]


def test_a_stop_signal_leaves_through_the_clean_up(monkeypatch: pytest.MonkeyPatch) -> None:
    cleaned = []

    async def stopped(args: object) -> None:
        try:
            os.kill(os.getpid(), signal.SIGTERM)
            await asyncio.sleep(5)
        finally:
            cleaned.append(True)

    monkeypatch.setattr(load, "run", stopped)
    before = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGHUP)}
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # so a missing handler fails this test and not the whole run
    try:
        with pytest.raises(SystemExit) as left:
            load.main(["--postgres-url", "postgresql://u@127.0.0.1/x", "--out", "x"])
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)

    assert (left.value.code, cleaned) == (128 + signal.SIGTERM, [True])


async def test_the_fake_vendor_answers_and_keeps_no_call_so_it_adds_no_memory() -> None:
    vendor = instant_vendor()
    with vendor.installed(BACKEND):
        async with AsyncWebRouter() as router:
            found = await router.search("q", vendor=BACKEND)

    assert found.vendor == BACKEND
    assert vendor.ledger.calls == ()


def _databases(url: str) -> set[str]:
    with engine(url).connect() as connection:
        return set(connection.execute(text("SELECT datname FROM pg_database WHERE datname LIKE 'load\\_%'")).scalars())


async def test_the_ramp_stops_at_the_first_rate_not_held(postgres_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("benchmarks.gateway.drive.held", lambda row: row["rate"] < 40)

    highest, bytes_per_call = await load.ramp(postgres_url, Load(rate=100, seconds=0.5, in_flight=100), Setup())

    assert highest == 30
    assert bytes_per_call > 0


@pytest.mark.usefixtures("folder")
def test_a_run_below_the_target_backs_off_times_every_call_and_leaves_no_database(
    postgres_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def ramped(*_: object) -> tuple[float, float]:
        return 5.0, 1000.0

    monkeypatch.setattr(load, "ramp", ramped)
    before, out = _databases(postgres_url), tmp_path / "load.jsonl"
    options = ["--rate", "10", "--seconds", "2", "--short-seconds", "2", "--in-flight", "50", "--processes", "2"]

    asyncio.run(load.run(load._args(["--postgres-url", postgres_url, "--out", str(out), *options])))

    rows = {row["run"]: row for row in map(json.loads, out.read_text().splitlines())}
    assert list(rows) == ["ramp", "direct", "untimed", "timed", "many-teams", "long"]
    assert rows["untimed"]["sql_ms"]["count"] == 0
    for name in ("timed", "many-teams", "long"):
        row, tables = rows[name], rows[name]["tables"]
        calls = row["outcomes"]["200"]
        assert (row["rate"], calls) == (4.5, 9)
        assert row["sql_ms"]["count"] == row["ledger_ms"]["count"] == calls
        assert 0 < row["sql_ms"]["p50"] <= row["ledger_ms"]["p50"]
        assert row["holds"] == {"settled": calls + load.WARM_UP.rate * load.WARM_UP.seconds}
        assert tables["budget_windows"]["updated"] == 4 * row["holds"]["settled"]
        assert tables["event_outbox"]["inserted"] == row["holds"]["settled"]
        assert row["timeline"]
        assert (row["processes"], len(row["gateway_cpu_s"])) == (2, 2)
    assert rows["long"]["tables"]["budget_windows"]["inserted"] == 4  # a team and a key for each process
    assert rows["many-teams"]["tables"]["budget_windows"]["inserted"] > 4
    assert _databases(postgres_url) == before


def test_a_gateway_that_dies_in_the_ramp_ends_it_and_leaves_no_database(
    postgres_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _databases(postgres_url)
    monkeypatch.setattr(Gateway, "forget_warm_up", lambda up: up.processes[0].process.kill())

    with pytest.raises(RuntimeError, match="the Gateway exited with -9"):
        asyncio.run(load.ramp(postgres_url, Load(rate=10, seconds=0.5, in_flight=5), Setup()))

    assert _databases(postgres_url) == before


@pytest.mark.usefixtures("folder")
def test_a_target_the_ramp_held_is_the_rate_of_every_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runs: list[Load] = []

    async def ramp(*_: object) -> tuple[float, float]:
        return 10.0, 1.0

    async def ran(*given: object) -> dict[str, Any]:
        runs.extend(each for each in given if isinstance(each, Load))
        return {}

    for name, fake in {"ramp": ramp, "direct": ran, "measure": ran}.items():
        monkeypatch.setattr(load, name, fake)
    options = ["--postgres-url", "postgresql://u@127.0.0.1/x", "--out", str(tmp_path / "x"), "--rate", "10"]
    asyncio.run(load.run(load._args(options)))

    assert [(each.rate, each.seconds) for each in runs] == [(10, 60)] * 4 + [(10, 3600)]
