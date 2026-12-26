"""When the next five minutes of a session cannot be held, or nobody knows whether they are."""

from __future__ import annotations

import dataclasses
import threading
from typing import Any

import pytest
from sqlalchemy import select, update
from tests.gateway.browser.blocks import BLOCK, charges, goes_on, held
from tests.gateway.browser.conftest import Stand, ended
from tests.gateway.browser.fleet import Fleet, fleet, until

from web_router_gateway.browser import constants, meter
from web_router_gateway.browser import session as session_module
from web_router_gateway.execution import ExecutionCode, ExecutionError
from web_router_gateway.storage.models import budget_reservations

__all__ = ["fleet"]


async def test_a_warned_session_goes_on_once_more_can_be_held(
    stand: Stand, fleet: Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, open_session = stand.browsers(browser=fleet.section())
    session = await open_session()
    asked = []

    def refuses(*args: Any) -> None:
        asked.append(args)
        raise ExecutionError(ExecutionCode.BUDGET_TEMPORARILY_RESERVED)

    with monkeypatch.context() as patched:
        patched.setattr(meter, "reserve_hold", refuses)
        await goes_on(stand.clock, session, 200)
        assert session.term.warning() is not None and len(asked) == 1
        await goes_on(stand.clock, session, constants.EXTEND_RETRY_SECONDS)
        assert len(asked) == 2
    await goes_on(stand.clock, session, constants.EXTEND_RETRY_SECONDS)
    assert session.term.warning() is None and held(stand) == [BLOCK, BLOCK]
    await session.close()


async def test_a_store_that_hangs_does_not_keep_a_session_open(
    stand: Stand, fleet: Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, open_session = stand.browsers(browser=fleet.section())
    session = await open_session()
    reserve, answers, asked = meter.reserve_hold, threading.Event(), []

    def hangs(*args: Any) -> None:
        asked.append(args)
        answers.wait(5)
        reserve(*args)

    monkeypatch.setattr(meter, "reserve_hold", hangs)
    await goes_on(stand.clock, session, 200)
    await goes_on(stand.clock, session, constants.EXTEND_RETRY_SECONDS)
    assert len(asked) == 1
    stand.clock.now += 85
    await until(lambda: fleet.one.handle.released)
    assert not session.task.done() and charges(stand) == [("held", None)]
    answers.set()
    await ended(session)
    assert [state for state, _ in charges(stand)] == ["settled", "released"]


@pytest.mark.parametrize("again", [True, False], ids=["asked-again", "ended-first"])
async def test_minutes_whose_hold_was_taken_but_not_answered_are_not_lost_or_held_twice(
    stand: Stand, fleet: Fleet, monkeypatch: pytest.MonkeyPatch, again: bool
) -> None:
    _, open_session = stand.browsers(browser=fleet.section())
    session = await open_session()
    reserve = meter.reserve_hold

    def loses_its_answer(*args: Any) -> None:
        reserve(*args)
        raise ExecutionError(ExecutionCode.BUDGET_STORE_UNAVAILABLE)

    with monkeypatch.context() as patched:
        patched.setattr(meter, "reserve_hold", loses_its_answer)
        await goes_on(stand.clock, session, 200)
    assert session.term.warning() is not None
    if again:
        await goes_on(stand.clock, session, constants.EXTEND_RETRY_SECONDS)
        assert session.term.warning() is None and session.term.left() > 300
    await session.close()
    assert [state for state, _ in charges(stand)] == ["settled", "released"]


@pytest.mark.parametrize("lost", ["", ":1"], ids=["first", "second"])
async def test_every_hold_is_renewed_and_losing_one_ends_the_session(
    stand: Stand, fleet: Fleet, monkeypatch: pytest.MonkeyPatch, lost: str
) -> None:
    monkeypatch.setattr(session_module, "HOLD_RENEW_SECONDS", 0.05)
    _, open_session = stand.browsers(browser=fleet.section())
    session = await open_session()
    await goes_on(stand.clock, session, 200)
    table = budget_reservations.c

    def expiries() -> list[int]:
        with stand.rig.engine.connect() as connection:
            return list(connection.execute(select(table.expires_at)).scalars())

    with stand.rig.engine.begin() as connection:
        connection.execute(update(budget_reservations).values(expires_at=1))
    await until(lambda: len(expiries()) == 2 and min(expiries()) > 1)
    assert not session.task.done()
    with stand.rig.engine.begin() as connection:
        gone = table.id == session._request_id + lost
        connection.execute(update(budget_reservations).where(gone).values(state="released", actual_micros=0))
    await ended(session)


async def test_a_first_hold_whose_id_is_taken_is_refused(stand: Stand, fleet: Fleet) -> None:
    _, open_session = stand.browsers(browser=fleet.section())
    session = await open_session()
    assert session._meter is not None
    again = dataclasses.replace(session._meter, held=0, _blocks=[])
    with pytest.raises(ExecutionError) as caught:
        again.reserve(session._grant)
    assert caught.value.code is ExecutionCode.DUPLICATE_REQUEST_ID and not again.held
    await session.close()


async def test_no_more_is_charged_than_the_minutes_held(stand: Stand, fleet: Fleet) -> None:
    _, open_session = stand.browsers(browser=fleet.section())
    session = await open_session()
    assert session._meter is not None and session._meter.begun(301) == BLOCK
    await session.close()
