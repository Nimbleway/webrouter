"""A budget change made while a data call opens its windows still reaches the windows that call opens."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine

from web_router_gateway.admin import budgets, keys
from web_router_gateway.budgets import key_windows
from web_router_gateway.budgets.periods import period_start

NOW = datetime(2026, 12, 17, 12, tzinfo=UTC)


@pytest.mark.parametrize("hard", [True, False])
def test_a_switch_while_a_call_opens_the_first_window_reaches_that_window(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, hard: bool
) -> None:
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "day", 1_000_000, hard=not hard, now=NOW)
    read = threading.Event()

    def slow_after_the_read(*args: object, **kwargs: object) -> str:
        if threading.current_thread() is caller:  # the call has read the budgets and is about to open its window
            read.set()
            time.sleep(0.3)
        return period_start(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(key_windows, "period_start", slow_after_the_read)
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
