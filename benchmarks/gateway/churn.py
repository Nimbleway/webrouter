"""What a run does to PostgreSQL, from the server's own statistics: updates, dead rows, vacuums, sizes, lock waits."""

from __future__ import annotations

import subprocess
import threading
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Connection, text
from tests.gateway.postgres import engine

MB = 1024 * 1024
TIMELINE_POINTS = 60
_TABLES = text("""
    SELECT relname, n_tup_ins AS inserted, n_tup_upd AS updated, n_tup_hot_upd AS hot_updated, n_dead_tup AS dead,
           vacuum_count + autovacuum_count AS vacuums, pg_table_size(relid) AS table_bytes,
           pg_indexes_size(relid) AS index_bytes,
           round(n_tup_hot_upd::numeric / nullif(n_tup_upd, 0), 4)::float AS hot_ratio
    FROM pg_stat_user_tables WHERE n_tup_ins > 0 ORDER BY relname""")
_WAITS = text("""
    SELECT wait_event, count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND wait_event_type = 'Lock' GROUP BY wait_event""")
_SIZE = text("SELECT pg_database_size(current_database())")
_OTHERS = text("""
    SELECT count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND backend_type = 'client backend' AND pid <> pg_backend_pid()""")
_HOLDS = text("SELECT state, count(*) FROM budget_reservations GROUP BY state")


def tables(connection: Connection) -> dict[str, dict[str, Any]]:
    """Every table written to; ``hot_ratio`` is the share of its updates that touched no index."""
    return {row.pop("relname"): row for row in map(dict, connection.execute(_TABLES).mappings())}


def left_behind(database: str) -> dict[str, Any]:
    """The database once the Gateway has stopped: each table, the holds by state, and the size."""
    with engine(database).execution_options(isolation_level="AUTOCOMMIT").connect() as connection:
        wait_alone(connection)
        holds = {str(state): int(n) for state, n in connection.execute(_HOLDS)}
        return {"tables": tables(connection), "holds": holds, "database_bytes": size(connection)}


def wait_alone(connection: Connection) -> None:
    """Wait for closed connections to be gone, since each adds its last counts to the statistics as it leaves."""
    deadline = time.monotonic() + 10
    while connection.execute(_OTHERS).scalar_one() and time.monotonic() < deadline:
        time.sleep(0.05)


def size(connection: Connection) -> int:
    return int(connection.execute(_SIZE).scalar_one())


@contextmanager
def watched(database: str, pids: list[int], seconds: float) -> Iterator[dict[str, Any]]:
    """Sample the database and the Gateway processes ``pids`` for the block; the dict is filled when it ends."""
    found: dict[str, Any] = {}
    stop = threading.Event()
    with ThreadPoolExecutor(1) as pool:
        watching = pool.submit(_watch, database, pids, max(1.0, seconds / TIMELINE_POINTS), stop)
        try:
            yield found
        finally:
            stop.set()
        found.update(watching.result())


def _watch(database: str, pids: list[int], every: float, stop: threading.Event) -> dict[str, Any]:
    """Lock waits each second, and one point of the timeline each ``every`` seconds."""
    start, samples, timeline = time.monotonic(), 0, list[dict[str, Any]]()
    total, most = Counter[str](), Counter[str]()
    with engine(database).execution_options(isolation_level="AUTOCOMMIT").connect() as connection:
        while not stop.wait(1.0):
            samples += 1
            for event, waiting in connection.execute(_WAITS):
                total[event] += waiting
                most[event] = max(most[event], waiting)
            elapsed = time.monotonic() - start
            if elapsed >= every * len(timeline):
                timeline.append({"at_s": round(elapsed), **_point(connection, pids)})
    waits = {event: {"mean_waiting": round(n / samples, 3), "max_waiting": most[event]} for event, n in total.items()}
    return {"lock_waits": waits, "timeline": timeline}


def _point(connection: Connection, pids: list[int]) -> dict[str, Any]:
    command = ["ps", "-o", "rss=", "-p", ",".join(map(str, pids))]
    rss = subprocess.run(command, capture_output=True, text=True, check=True).stdout
    windows = tables(connection).get("budget_windows", {})
    return {
        "gateway_mb": round(sum(map(int, rss.split())) / 1024, 1),
        "database_mb": round(size(connection) / MB, 1),
        "window_dead_rows": windows.get("dead"),
        "window_bytes": windows.get("table_bytes", 0) + windows.get("index_bytes", 0),
    }
