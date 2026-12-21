"""Compare whole-chain and per-attempt holds: replay the same traces on both stores, and write the raw rows.

    uv run python -m benchmarks.gateway.run --out /tmp/holds
    WEBROUTER_TEST_POSTGRES_URL=postgresql://... uv run python -m benchmarks.gateway.run --out /tmp/holds

Offline: every backend is the fake vendor, and no key is read. SQLite always
runs; PostgreSQL runs when the accounting tests would find one (see
``tests/gateway/accounting/README.md``). Each trace's window holds everything
its calls owe, times ``--fill``, so with perfect holds nothing is refused.
Writes ``rows.jsonl`` (one row per store, strategy, trace and worker count) and
``ten_dollar.json``, and prints a summary.
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import product
from pathlib import Path
from typing import Any

from benchmarks.gateway.holds import STRATEGIES
from benchmarks.gateway.measure import Cell, measure
from benchmarks.gateway.stores import Ledger, postgres_ledger, sqlite_ledger
from benchmarks.gateway.trace import PROFILES, generate
from tests.gateway.accounting import postgres

from benchmarks.gateway import ten_dollar


def _args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="folder for rows.jsonl and ten_dollar.json")
    parser.add_argument("--calls", type=int, default=200, help="calls per trace")
    parser.add_argument("--workers", default="1,8,32", help="concurrent agents, comma-separated")
    parser.add_argument("--latency-ms", default="0,20", help="mean time per attempt, comma-separated")
    parser.add_argument("--profiles", default=",".join(PROFILES), help="price profiles, comma-separated")
    parser.add_argument("--fill", type=_fill, default=1.25, help="window limit as a multiple of what the calls owe")
    parser.add_argument("--seed", type=int, default=0)
    return parser.parse_args(argv)


def _fill(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"--fill must be a positive number, not {text}")
    return value


def _ints(text: str) -> list[int]:
    return [int(part) for part in text.split(",") if part]


@contextmanager
def _ledgers() -> Iterator[dict[str, Ledger]]:
    """SQLite, and PostgreSQL when a server is configured or a container is asked for."""
    try:
        with postgres.server() as url:
            yield {"sqlite": sqlite_ledger, "postgres": postgres_ledger(url)}
    except postgres.Unavailable as reason:
        print(f"postgres skipped: {reason}")
        yield {"sqlite": sqlite_ledger}


def _cells(args: argparse.Namespace, stores: list[str]) -> Iterator[Cell]:
    """One trace per profile and latency, replayed on every store, worker count and strategy, in that order."""
    for name, latency in product(args.profiles.split(","), _ints(args.latency_ms)):
        trace = generate(PROFILES[name], args.calls, latency / 1000, args.seed)
        limit = math.ceil(trace.owed_micros() * args.fill)
        for store, workers, strategy in product(stores, _ints(args.workers), STRATEGIES):
            yield Cell(store, strategy, workers, trace, limit)


def _line(row: dict[str, Any]) -> str:
    return (
        f"{row['store']:<8} {row['trace']:<18} {row['workers']:>3}w {row['strategy']:<11}"
        f" ok {row['answered']:>4}  429 {row['refused_429']:>4} (false {row['false_refusals']:>4})"
        f"  402 {row['refused_402']:>3}  use {row['utilization']:>6.1%}  {row['calls_per_s']:>7.1f} calls/s"
        f"  lock p99 {row['lock_wait_ms']['p99']} ms  sql p99 {row['sql_ms']['p99']} ms"
    )


def main(argv: list[str] | None = None) -> None:
    args = _args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    with _ledgers() as ledgers, (args.out / "rows.jsonl").open("w", encoding="utf-8") as rows:
        for cell in _cells(args, list(ledgers)):
            row = measure(ledgers[cell.store], cell)
            rows.write(json.dumps(row) + "\n")
            print(_line(row), flush=True)
        windows = [ten_dollar.run(ledger, actual, name) for name, ledger in ledgers.items() for actual in (0.01, 0.50)]
    (args.out / "ten_dollar.json").write_text(json.dumps(windows, indent=2) + "\n", encoding="utf-8")
    for window in windows:
        print(
            f"$10 window, {window['store']}, ${window['actual_usd']} actuals:",
            window["first_wave"],
            window["retry_wave"],
        )


if __name__ == "__main__":
    main()
