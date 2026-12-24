"""Opening a budget window beside other work: a budget change still reaches it, and other keys do not wait for it."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import Engine, text

from web_router_gateway.admin import budgets, keys
from web_router_gateway.budgets import key_windows, windows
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

    monkeypatch.setattr(windows, "current_window", slow_after_the_read)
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


def test_one_key_opening_its_window_holds_up_no_other_key(engine: Engine) -> None:
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite has one writer")
    first, second = (keys.create_key(engine, name).kid for name in ("first", "second"))
    budgets.set_budget(engine, second, "day", 1_000_000, now=NOW)
    with engine.connect() as slow, engine.connect() as other, slow.begin():
        windows.use_window(slow, f"key:{first}", "day", 1_000_000, hard=True, now=NOW, zone="UTC")
        with other.begin():
            other.execute(text("SET lock_timeout = '2s'"))  # a wait on the open transaction fails the test
        assert key_windows.open_windows(other, second, now=NOW)
        with other.begin():
            other.execute(text("UPDATE meta SET config_version = config_version + 1"))  # what a key change writes
