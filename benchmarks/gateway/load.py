"""Measure the Gateway end to end: REST latency, ledger SQL time and what an hour of calls does to PostgreSQL.

    python -m benchmarks.gateway.load --postgres-url postgresql://postgres@127.0.0.1/postgres --out /tmp/load.jsonl

Offline: the vendor is the fake one, answering at once, and the PostgreSQL server must be on this machine. A ramp
first raises the rate in steps up to the target; every later run uses the target if the Gateway held it, or
else 90% of the last rate it did hold. Each run has an empty database of its own, dropped afterwards. Writes one JSON
row per run, the long one last; see README.md for what each field means.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import signal
import sys
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

import httpx
from benchmarks.gateway.churn import MB, left_behind, size, watched
from benchmarks.gateway.drive import OK, Load, drive
from benchmarks.gateway.gateway_child import BACKEND, instant_vendor
from benchmarks.gateway.gateway_process import Gateway, Setup, clients, gateway
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, ProgrammingError
from tests.gateway.postgres import engine, scratch_database

from web_router import AsyncWebRouter

LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}
RAMP_STEPS = 10
BACK_OFF = 0.9
WARM_UP = Load(rate=20, seconds=3, in_flight=60)
SPREAD_TEAMS = 50
DISK_MARGIN, SPARE_BYTES = 2, 5 * 1024 * MB
_SETTINGS = text("""
    SELECT name, setting FROM pg_settings WHERE name IN
    ('server_version', 'fsync', 'synchronous_commit', 'wal_sync_method', 'shared_buffers')""")


def local_url(value: str) -> str:
    """A URL on this machine; its options are refused too, since ``?host=`` would replace the host checked here."""
    try:
        url = make_url(value)
    except (ArgumentError, ValueError):
        raise argparse.ArgumentTypeError("not a database URL") from None  # argparse would print it, password and all
    if url.get_backend_name() != "postgresql" or url.host not in LOCAL_HOSTS or url.query:
        raise argparse.ArgumentTypeError(f"must be postgresql:// on {sorted(LOCAL_HOSTS)}, with no ?options")
    return value


def _positive(value: str) -> float:
    if not 0 < float(value) < float("inf"):  # false for nan too
        raise argparse.ArgumentTypeError("must be a number above 0")
    return float(value)


def _count(value: str) -> int:
    if int(value) < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return int(value)


def _new_file(value: str) -> Path:
    if Path(value).exists() or not Path(value).parent.is_dir():
        raise argparse.ArgumentTypeError("must be a new file, in a folder that exists")
    return Path(value)


def _args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--postgres-url", type=local_url, required=True, help="a superuser on a local server")
    parser.add_argument("--out", type=_new_file, required=True, help="file for the rows, one JSON object per line")
    parser.add_argument("--rate", type=_positive, default=500, help="target calls per second")
    parser.add_argument("--seconds", type=_positive, default=3600, help="length of the long run")
    parser.add_argument("--short-seconds", type=_positive, default=60, help="length of each short run")
    parser.add_argument("--processes", type=_count, default=1, help="Gateway processes, each with a team of its own")
    parser.add_argument(
        "--in-flight", type=_count, default=200, help="most calls open at once; more are counted unsent"
    )
    return parser.parse_args(argv)


def _clients(load: Load) -> AbstractAsyncContextManager[list[httpx.AsyncClient]]:
    return clients(max(load.in_flight, WARM_UP.in_flight))


async def _warm_up(up: Gateway, free: list[httpx.AsyncClient]) -> None:
    await drive(up.caller(free), WARM_UP)
    up.forget_warm_up()


def _size(database: str) -> int:
    with engine(database).connect() as connection:
        return size(connection)


async def ramp(server: str, load: Load, setup: Setup) -> tuple[float, float]:
    """The highest rate held on the way up to ``load``'s (0 when none is), and the database bytes a call adds."""
    highest, answered = 0.0, 0
    with scratch_database(server, "load") as database, gateway(database, setup) as up:
        async with _clients(load) as free:
            await _warm_up(up, free)
            before = _size(database)
            for step in range(1, RAMP_STEPS + 1):
                row = await drive(up.caller(free), load._replace(rate=load.rate * step / RAMP_STEPS))
                answered += row["outcomes"].get(OK, 0)
                print(f"ramp: {row['rate']:g}/s due, {row['answered_per_s']}/s answered", flush=True)
                if not row["held"]:
                    break
                highest = row["rate"]
        up.stop()  # raises for a Gateway that died, which would otherwise read as a rate it did not hold
        return highest, (_size(database) - before) / max(1, answered)


async def measure(server: str, load: Load, setup: Setup) -> dict[str, Any]:
    """One run on an empty database: what the caller saw, what the ledger took, and what PostgreSQL was left with."""
    with scratch_database(server, "load") as database, gateway(database, setup) as up:
        async with _clients(load) as free:
            await _warm_up(up, free)
            with watched(database, [each.process.pid for each in up.processes], load.seconds) as churn:
                row = await drive(up.caller(free), load)
        return {**setup._asdict(), **row, **up.stop(), **churn, **left_behind(database)}


async def direct(load: Load) -> dict[str, Any]:
    """The same calls through the library in this process, with no Gateway: what its latency is compared with."""
    with instant_vendor().installed(BACKEND):
        async with AsyncWebRouter() as router:

            async def call(n: int) -> str:
                await router.search(f"q{n}", vendor=BACKEND)
                return OK

            await drive(call, WARM_UP)
            return await drive(call, load)


def inspect(server: str) -> tuple[Path, dict[str, str]]:
    """The server's data folder, and the settings that decide what a commit costs."""
    try:
        with engine(server).connect() as connection:
            folder = Path(connection.execute(text("SHOW data_directory")).scalar_one())
            settings = {str(name): str(value) for name, value in connection.execute(_SETTINGS)}
    except ProgrammingError:
        raise SystemExit("the user in --postgres-url must be a superuser, to find the server's data folder") from None
    if not folder.exists():
        raise SystemExit(f"{folder} is not on this machine: run PostgreSQL here, and not in a container")
    return folder, settings


def check_disk(folder: Path, calls: float, bytes_per_call: float) -> None:
    """Refuse a run whose database may not fit: twice the estimate, and room for PostgreSQL's log and all else."""
    needed, free = calls * bytes_per_call * DISK_MARGIN + SPARE_BYTES, shutil.disk_usage(folder).free
    print(f"disk: about {calls * bytes_per_call / MB:,.0f} MB of rows; {free / MB:,.0f} MB free", flush=True)
    if free < needed:
        raise SystemExit(f"not enough disk: this run wants {needed / MB:,.0f} MB free, and {free / MB:,.0f} MB is")


async def run(args: argparse.Namespace) -> None:
    server, short = args.postgres_url, Load(args.rate, args.short_seconds, args.in_flight)
    folder, settings = inspect(server)
    setup = Setup(teams=args.processes, processes=args.processes)

    def write(name: str, row: dict[str, Any]) -> None:
        row |= {"cpus": os.cpu_count(), "load_average": os.getloadavg(), "postgres": settings}
        with args.out.open("a", encoding="utf-8") as rows:
            rows.write(json.dumps({"run": name, **row}) + "\n")
        print(name, {k: v for k, v in row.items() if k not in ("tables", "timeline")}, flush=True)

    highest, bytes_per_call = await ramp(server, short._replace(seconds=args.short_seconds / RAMP_STEPS), setup)
    held = {"target_rate": args.rate, "highest_held": highest, "bytes_per_call": round(bytes_per_call)}
    write("ramp", {**setup._asdict(), **held})
    if not highest:
        raise SystemExit("the Gateway held no rate of the ramp: the machine is too busy, or --rate too high")
    rate = args.rate if highest >= args.rate else highest * BACK_OFF
    long, short = Load(rate, args.seconds, args.in_flight), short._replace(rate=rate)
    check_disk(folder, rate * max(args.seconds, args.short_seconds), bytes_per_call)
    write("direct", await direct(short))
    write("untimed", await measure(server, short, setup._replace(timed=False)))
    write("timed", await measure(server, short, setup))
    write("many-teams", await measure(server, short, setup._replace(teams=SPREAD_TEAMS)))
    write("long", await measure(server, long, setup))


def main(argv: list[str] | None = None) -> None:
    args = _args(argv)
    for stop in (signal.SIGTERM, signal.SIGHUP):  # leave through the clean-up, so the database is dropped
        signal.signal(stop, lambda number, _: sys.exit(128 + number))
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
