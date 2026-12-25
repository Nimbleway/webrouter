"""What the load test reads from PostgreSQL's own statistics."""

from __future__ import annotations

import os
import threading
import time

from benchmarks.gateway.churn import tables, wait_alone, watched
from sqlalchemy import text

from tests.gateway.postgres import engine, scratch_database


def _run(database: str, *statements: str) -> None:
    with engine(database).begin() as connection:
        for statement in statements:
            connection.execute(text(statement))


def test_the_hot_ratio_counts_updates_that_touched_no_index(postgres_url: str) -> None:
    with scratch_database(postgres_url, "churn") as database:
        _run(database, "CREATE TABLE t (id int PRIMARY KEY, n int)", "INSERT INTO t VALUES (1, 0)")
        _run(database, "UPDATE t SET n = 1", "UPDATE t SET n = 2", "UPDATE t SET n = 3", "UPDATE t SET id = 2")
        with engine(database).execution_options(isolation_level="AUTOCOMMIT").connect() as connection:
            wait_alone(connection)
            found = tables(connection)["t"]

    assert (found["inserted"], found["updated"], found["hot_ratio"]) == (1, 4, 0.75)


def test_a_connection_waiting_for_a_lock_is_counted(postgres_url: str) -> None:
    with scratch_database(postgres_url, "churn") as database:
        _run(database, "CREATE TABLE t (id int)")
        with engine(database).begin() as holder:
            holder.execute(text("LOCK TABLE t"))
            waiter = threading.Thread(target=_run, args=(database, "LOCK TABLE t"))
            waiter.start()
            with watched(database, [os.getpid()], 1) as found:
                time.sleep(3)
        waiter.join()

    assert found["lock_waits"]["relation"]["max_waiting"] == 1
    assert found["timeline"][0]["gateway_mb"] > 0
