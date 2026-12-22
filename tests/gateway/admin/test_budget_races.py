"""A budget change made while a data call opens its windows still reaches the windows that call opens."""

from __future__ import annotations

import contextlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import Engine

from web_router_gateway.admin import budgets, keys
from web_router_gateway.budgets import key_windows
from web_router_gateway.budgets.windows import current_window

NOW = datetime(2026, 12, 17, 12, tzinfo=UTC)


@pytest.mark.parametrize("hard", [True, False])
def test_a_switch_while_a_call_opens_the_first_window_reaches_that_window(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, hard: bool
) -> None:
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "day", 1_000_000, hard=not hard, now=NOW)
    read = threading.Event()

    def slow_after_the_read(*args: Any) -> Any:
        if threading.current_thread() is caller:  # the call has read the budgets and is about to open its window
            read.set()
            time.sleep(0.3)
        return current_window(*args)

    monkeypatch.setattr(key_windows, "current_window", slow_after_the_read)
    failures: list[BaseException] = []

    def call() -> None:
        try:
            with engine.connect() as connection:
                key_windows.open_windows(connection, kid, now=NOW)
        except BaseException as exc:
            failures.append(exc)

    caller = threading.Thread(target=call)
    caller.start()
    assert read.wait(10)
    budgets.set_budget(engine, kid, "day", 1_000_000, hard=hard, now=NOW)
    caller.join(30)
    assert not failures and not caller.is_alive()
    (day,) = budgets.read_usage(engine, kid, now=NOW)
    assert (day.hard, day.window_hard) == (hard, hard)


def test_calls_that_disagree_on_the_time_zone_open_one_window(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "day", 1_000_000)
    looked = threading.Barrier(2)
    late = NOW.replace(hour=16)  # the 17th in UTC, already the 18th in Tokyo

    def both_look_first(*args: Any) -> Any:
        found = current_window(*args)
        with contextlib.suppress(threading.BrokenBarrierError):
            looked.wait(0.5)  # breaks when the other call is kept waiting, as it must be
        return found

    def call(zone: str) -> list[int]:
        with engine.connect() as connection:
            return key_windows.open_windows(connection, kid, timezone=zone, now=late)

    monkeypatch.setattr(key_windows, "current_window", both_look_first)
    with ThreadPoolExecutor(2) as pool:
        utc, tokyo = pool.map(call, ["UTC", "Asia/Tokyo"])
    assert utc == tokyo
