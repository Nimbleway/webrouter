"""How long a wait, a person's control and an idle session last."""

from __future__ import annotations

import asyncio

import pytest
from tests.gateway.api.test_refusals import refusal
from tests.gateway.browser.conftest import Stand
from tests.gateway.browser.desk import Desk, desk, later
from tests.gateway.browser.fleet import fleet

from web_router_gateway.browser import constants as c

__all__ = ["desk", "fleet"]


async def test_giving_control_to_whoever_has_it_changes_nothing(desk: Desk, stand: Stand) -> None:
    await desk.ask()
    await later(stand, c.WAITING_SECONDS)
    assert (await desk.given("agent"))["takeover"] == "nobody_came"
    await desk.given("person")
    await later(stand, c.PERSON_SECONDS - 10)
    await desk.given("person")
    await later(stand, 10)
    assert await desk.control() == ("nobody", None)


async def test_when_nobody_comes_the_agent_gets_control_back(desk: Desk, stand: Stand) -> None:
    await desk.ask()
    stand.clock.now += c.WAITING_SECONDS - 1
    assert await desk.control() == ("nobody", "waiting")
    stand.clock.now += 1
    assert await desk.control() == ("agent", "nobody_came")
    assert (await desk.press()).status_code == 200


async def test_a_persons_time_ends_with_nobody_in_control(desk: Desk, stand: Stand) -> None:
    await desk.given("person")
    await later(stand, c.PERSON_SECONDS - 1)
    assert await desk.control() == ("person", None)
    await later(stand, 1)
    assert await desk.control() == ("nobody", None)
    refusal(await desk.press(), 409, "person_in_control")
    assert (await desk.given("agent"))["control"] == "agent"


@pytest.mark.parametrize("to", ["person", "agent"])
async def test_idle_time_counts_again_from_the_last_change_of_control(desk: Desk, stand: Stand, to: str) -> None:
    await later(stand, c.IDLE_SECONDS - 10)
    await desk.press()
    await desk.given("person")
    if to == "person":  # who keeps it until their time is up, which leaves nobody in control
        await later(stand, c.PERSON_SECONDS)
        assert await desk.control() == ("nobody", None)
    else:
        await later(stand, c.IDLE_SECONDS + 10)
        await desk.given("agent")
    await later(stand, c.IDLE_SECONDS - 10)
    if to == "person":
        refusal(await desk.press(), 409, "person_in_control")  # which is no action
    assert (await desk.agent.get(desk.path)).status_code == 200
    await later(stand, 11)
    await asyncio.sleep(0.1)
    refusal(await desk.agent.get(desk.path), 400, "invalid_request")
