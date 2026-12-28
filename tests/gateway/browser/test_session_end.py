"""However a session ends, the vendor is asked to release it and the key is charged once: its minutes, or its hold."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from tests.gateway.browser.conftest import FIVE_MINUTES_MICROS, FULL_MICROS, MINUTE_MICROS, Stand, ended, until
from tests.gateway.execution.conftest import NARROW, TEAM, WIDE

from web_router_gateway.api.registry import ApiError
from web_router_gateway.browser import session as session_module
from web_router_gateway.browser.constants import IDLE_SECONDS, MSG_BETWEEN, MSG_ONE_SESSION
from web_router_gateway.browser.meter import Meter
from web_router_gateway.budgets import recover_orphans
from web_router_gateway.budgets.events import discard
from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant
from web_router_gateway.execution.constants import HOLD_SECONDS
from web_router_gateway.storage.models import budget_reservations


async def test_a_closed_session_is_charged_its_minutes_rounded_up_in_one_row(stand: Stand) -> None:
    _, open_session = stand.browsers()
    session = await open_session()
    assert stand.holds() == [("held", None)]
    stand.clock.now += 61
    await session.close()
    assert asyncio.all_tasks() == {asyncio.current_task()}  # its renewal stopped with it

    assert not stand.steel.running
    assert stand.holds() == [("settled", 2 * MINUTE_MICROS)]
    (event,) = stand.events()
    assert (event.method, event.selected_backend, event.outcome) == ("browser", "steel", "answered")
    assert (event.key_id, event.team_id, event.estimated_micros) == (WIDE.kid, TEAM, FULL_MICROS)
    assert event.total_ms == 61_000


async def test_an_idle_session_ends_after_five_minutes(stand: Stand) -> None:
    _, open_session = stand.browsers()
    session = await open_session()
    stand.clock.now += 299
    await asyncio.sleep(0.05)
    assert not session.task.done()
    stand.clock.now += 1
    await ended(session)
    assert not stand.steel.running
    assert stand.holds() == [("settled", FIVE_MINUTES_MICROS)]


@pytest.mark.parametrize("idle", [False, True])
async def test_a_key_is_told_to_retry_at_every_moment_its_session_opens_or_ends(stand: Stand, idle: bool) -> None:
    _, open_session = stand.browsers()

    async def refusals(done: Callable[[], object]) -> set[str]:
        """What each open is told, asked on every turn of the loop until ``done`` is true."""
        told = set()
        async with asyncio.timeout(5):
            while not done():
                with pytest.raises((ApiError, ExecutionError)) as refused:
                    await open_session()
                told.add(refused.value.message)
                time.sleep(0.001)  # blocks the loop, so no turn is missed, and lets the store's thread run
                await asyncio.sleep(0)
        return told

    opening = asyncio.create_task(open_session())
    await asyncio.sleep(0)
    told = await refusals(opening.done)
    session = await opening
    in_use = MSG_ONE_SESSION.format(id=session.id)
    assert told <= {MSG_BETWEEN, in_use}
    if idle:
        stand.clock.now += IDLE_SECONDS
        assert await refusals(lambda: not len(session.pages)) == {in_use}
    else:
        session.end()
    assert await refusals(session.task.done) == {MSG_BETWEEN}
    assert not stand.steel.running


async def test_a_session_found_open_past_its_limit_is_charged_no_more_than_its_hold(stand: Stand) -> None:
    _, open_session = stand.browsers()
    session = await open_session()
    stand.clock.now += 2 * HOLD_SECONDS
    await ended(session)
    assert stand.holds() == [("settled", FULL_MICROS)]


async def test_a_session_in_use_ends_even_mid_action_when_a_hold_never_renewed_would_expire(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    reserve = Meter.reserve

    def slow(meter: Meter, grant: Grant) -> None:
        reserve(meter, grant)
        stand.clock.now += 30

    monkeypatch.setattr(Meter, "reserve", slow)
    _, open_session = stand.browsers()
    session = await open_session()

    async def stuck(_: object) -> None:
        await asyncio.Event().wait()

    acting = asyncio.create_task(session.pages.run(session.id, "browser_goto", stuck))
    stand.clock.now += HOLD_SECONDS - 31
    await asyncio.sleep(0.05)
    assert not session.task.done()
    stand.clock.now += 1
    await ended(session)
    acting.cancel()
    assert not stand.steel.running
    assert stand.holds() == [("settled", FULL_MICROS)]


async def test_a_stop_ends_every_session_and_refuses_new_ones(stand: Stand) -> None:
    table, open_session = stand.browsers()
    await open_session(WIDE)
    await open_session(NARROW)
    await table.aclose()
    assert not stand.steel.running
    assert stand.holds() == [("settled", MINUTE_MICROS)] * 2
    with pytest.raises(ExecutionError) as caught:
        await open_session()
    assert caught.value.code is ExecutionCode.GATEWAY_BUSY


async def test_a_failed_renewal_is_tried_again_and_the_session_goes_on(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "HOLD_RENEW_SECONDS", 0.05)
    renew, tries = Meter.renew, []

    def failing_once(meter: Meter) -> bool:
        tries.append(meter)
        if len(tries) == 1:
            raise OperationalError("renew", {}, Exception("store away"))
        return renew(meter)

    monkeypatch.setattr(Meter, "renew", failing_once)
    _, open_session = stand.browsers()
    session = await open_session()
    expiry = select(budget_reservations.c.expires_at)
    with stand.rig.engine.begin() as connection:
        connection.execute(budget_reservations.update().values(expires_at=1))
    await until(lambda: len(tries) >= 3)
    with stand.rig.engine.connect() as connection:
        assert connection.execute(expiry).scalar_one() > 1
    await session.close()
    assert stand.holds() == [("settled", MINUTE_MICROS)]


async def test_a_session_whose_hold_is_gone_ends_and_is_charged_its_minutes(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "HOLD_RENEW_SECONDS", 0.05)
    _, open_session = stand.browsers()
    session = await open_session()
    with stand.rig.engine.connect() as connection:
        long_after = int(time.time()) + 10 * HOLD_SECONDS
        assert len(recover_orphans(connection, long_after, sink=discard)) == 1
    assert stand.holds() == [("settled", FULL_MICROS)]
    await ended(session)
    assert not stand.steel.running
    assert stand.holds() == [("settled", MINUTE_MICROS)]
