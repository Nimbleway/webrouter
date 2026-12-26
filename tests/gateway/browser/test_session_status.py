"""What a session says of itself while it lives: its state, the time it has left and what it has cost so far."""

from __future__ import annotations

import asyncio

import pytest
from tests.gateway.browser.conftest import FIVE_MINUTES_MICROS, FULL_MICROS, MINUTE_MICROS, Client, Stand, app_of

SESSIONS = "/v1/browser/sessions"


@pytest.mark.parametrize(
    ("seconds", "left", "micros"),
    [(0, 600, MINUTE_MICROS), (60, 540, MINUTE_MICROS), (240.5, 359, FIVE_MINUTES_MICROS), (700, 0, FULL_MICROS)],
)
async def test_the_time_left_and_the_cost_so_far_follow_the_clock_and_match_the_charge(
    stand: Stand, seconds: float, left: int, micros: int
) -> None:
    _, open_session = stand.browsers()
    session = await open_session()
    stand.clock.now += seconds
    assert (session.term.seconds_left(), session.cost_micros()) == (left, micros)
    await session.close()
    assert stand.holds() == [("settled", micros)]


async def test_a_session_reads_as_closing_until_it_is_charged(gateway: Client, stand: Stand) -> None:
    async with gateway(app_of(stand)) as client:
        path = f"{SESSIONS}/{(await client.post(SESSIONS)).json()['session_id']}"
        stand.steel.gate = asyncio.Event()
        stand.clock.now += 601  # its age ends it, and its vendor takes its time to answer
        while not stand.steel.releases:
            await asyncio.sleep(0.01)
        status = (await client.get(path)).json()
        assert (status["state"], status["seconds_left"]) == ("closing", 0)
        stand.steel.gate.set()
        assert (await client.delete(path)).json()["state"] == "closed"


async def test_a_status_read_does_not_keep_an_idle_session_open(gateway: Client, stand: Stand) -> None:
    app = app_of(stand)
    async with gateway(app) as client:
        path = f"{SESSIONS}/{(await client.post(SESSIONS)).json()['session_id']}"
        stand.clock.now += 200
        assert (await client.get(path)).json()["state"] == "open"
        stand.clock.now += 101
        for _ in range(500):
            if not stand.steel.running:
                break
            await asyncio.sleep(0.01)
    assert not stand.steel.running
