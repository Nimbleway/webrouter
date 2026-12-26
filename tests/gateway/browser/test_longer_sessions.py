"""Sessions of up to ``browser.max_minutes``: a worker's minutes are held five at a time, a vendor's all at once."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest
from pydantic import ValidationError
from tests.gateway.browser.blocks import BLOCK, charges, goes_on, held
from tests.gateway.browser.conftest import (
    MAY_BROWSE,
    MINUTE_MICROS,
    Client,
    Stand,
    app_of,
    ended,
    opened,
)
from tests.gateway.browser.fleet import MINUTE, Fleet, fleet, until
from tests.gateway.execution.conftest import SET, TEAM
from tests.gateway.mcp.conftest import call, rpc

from web_router.constants_mcp_env import MCP_MSG_BROWSER_READ_CUT
from web_router_gateway.browser import constants
from web_router_gateway.browser.term import Term
from web_router_gateway.config import GatewayConfig
from web_router_gateway.execution import Grant

__all__ = ["fleet"]

FIVE_MINUTES_ONLY = Grant(SET, methods=MAY_BROWSE.methods, max_cost_micros=BLOCK)


async def test_a_workers_minutes_are_held_five_at_a_time_and_charged_as_one_session(stand: Stand, fleet: Fleet) -> None:
    _, open_session = stand.browsers(browser=fleet.section(max_minutes=12))
    session = await open_session()
    assert fleet.one.opened[0].timeout == 720
    await goes_on(stand.clock, session, 179)
    assert held(stand) == [BLOCK]
    await goes_on(stand.clock, session, 1)
    assert held(stand) == [BLOCK, BLOCK] and session.term.seconds_left() == 540
    await goes_on(stand.clock, session, 290)
    await goes_on(stand.clock, session, 10)
    assert held(stand) == [BLOCK, BLOCK, 2 * MINUTE]
    await goes_on(stand.clock, session, 210)
    assert held(stand) == [BLOCK, BLOCK, 2 * MINUTE] and session.cost_micros() == 12 * MINUTE
    stand.clock.now += 30
    await ended(session)
    assert charges(stand) == [("settled", BLOCK), ("settled", BLOCK), ("settled", 2 * MINUTE)]
    events = stand.events()
    assert len({event.request_id for event in events}) == 1
    assert [event.selected_backend for event in events] == ["workers"] * 3
    assert sorted(event.answered_position is None for event in events) == [False, True, True]
    assert sorted(event.total_ms is None for event in events) == [False, True, True]


async def test_minutes_held_and_not_begun_are_given_back(stand: Stand, fleet: Fleet) -> None:
    _, open_session = stand.browsers(browser=fleet.section())
    session = await open_session()
    await goes_on(stand.clock, session, 200)
    assert held(stand) == [BLOCK, BLOCK]
    assert session._handle is not None
    await session._handle.goto("https://example.com/")  # a session is charged until its worker's last answer
    await session.close()
    assert charges(stand) == [("settled", 4 * MINUTE), ("released", 0)]


async def test_an_agent_is_warned_when_no_more_minutes_can_be_held(gateway: Client, stand: Stand, fleet: Fleet) -> None:
    async with gateway(app_of(stand, FIVE_MINUTES_ONLY, browser=fleet.section())) as client:
        session = {"session_id": await opened(client)}
        before = await call(client, "browser_status", session)
        assert before["structuredContent"]["seconds_left"] == 600 and "note" not in before["structuredContent"]
        stand.clock.now += 200
        await asyncio.sleep(0.05)
        warning = constants.MSG_NOT_EXTENDED.format(seconds=100)
        status = (await call(client, "browser_status", session))["structuredContent"]
        assert (status["seconds_left"], status["note"]) == (100, warning)
        pressed = await call(client, "browser_press", {**session, "key": "Enter"})
        assert pressed["structuredContent"]["note"] == warning
        assert next(iter(pressed["structuredContent"])) == "origin"  # the mark of a page's text still comes first
        stand.clock.now += 100
        await until(lambda: fleet.one.handle.released)
    await until(lambda: charges(stand) == [("settled", BLOCK)])


async def test_a_warning_comes_after_the_answers_own_note(
    gateway: Client, page_text: Callable[[str], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    page_text("x" * (constants.MAX_PAGE_TEXT + 1))
    monkeypatch.setattr(Term, "warning", lambda _: "It ends soon.")
    async with gateway() as client:
        answer = await call(client, "browser_read", {"session_id": await opened(client)})
    note = answer["structuredContent"]["note"]
    assert MCP_MSG_BROWSER_READ_CUT in note and note.endswith(" It ends soon.")


async def test_a_vendors_session_holds_all_its_minutes_at_once(stand: Stand) -> None:
    _, open_session = stand.browsers(browser={"enabled": True, "max_minutes": 60})
    session = await open_session()
    assert stand.steel.opens[0]["timeout"] == 3_600_000
    whole = held(stand)
    assert len(whole) == 1 and whole[0] == pytest.approx(60 * MINUTE_MICROS, abs=60)
    for _ in range(14):
        await goes_on(stand.clock, session, 250)
    assert held(stand) == whole and session.term.seconds_left() == 100
    await session.close()


async def test_a_budget_with_room_for_five_minutes_opens_a_workers_session(stand: Stand, fleet: Fleet) -> None:
    budget = {"id": TEAM, "budgets": [{"limit_usd": BLOCK / 1_000_000, "period": "day"}]}
    _, open_session = stand.browsers(teams=[budget], browser=fleet.section(max_minutes=60))
    session = await open_session()
    await goes_on(stand.clock, session, 200)
    assert session.term.warning() is not None
    await session.close()


async def test_a_session_shorter_than_five_minutes_holds_only_its_own(stand: Stand, fleet: Fleet) -> None:
    _, open_session = stand.browsers(browser=fleet.section(max_minutes=2))
    session = await open_session()
    await goes_on(stand.clock, session, 60)
    assert held(stand) == [2 * MINUTE]
    stand.clock.now += 60
    await ended(session)


async def test_an_agent_is_told_how_long_a_session_may_last(gateway: Client) -> None:
    async with gateway(browser={"enabled": True, "max_minutes": 45}) as client:
        tools = {tool["name"]: tool["description"] for tool in (await rpc(client, "tools/list"))["tools"]}
        assert "45 minutes" in tools["browser_open"]
        result = await call(client, "browser_open", {})
        assert "or 45 minutes after it opened" in result["structuredContent"]["note"]


@pytest.mark.parametrize("minutes", [0, 61, True, 2.5])
def test_a_length_no_session_may_have_is_refused(minutes: object) -> None:
    with pytest.raises(ValidationError):
        GatewayConfig.model_validate({"browser": {"max_minutes": minutes}})
