"""Passing a session between its agent, a person and nobody."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from tests.gateway.api.test_refusals import refusal
from tests.gateway.browser.desk import PRESS, Desk, desk
from tests.gateway.browser.fleet import Fleet, fleet, until

from web_router_gateway.browser import constants as c
from web_router_gateway.browser.term import Term
from web_router_gateway.browser_worker import constants as w
from web_router_gateway.browser_worker import control as worker_control

__all__ = ["desk", "fleet"]


async def test_a_person_gets_the_page_and_the_agent_gets_it_back(desk: Desk, fleet: Fleet) -> None:
    assert (await desk.press()).status_code == 200
    assert (await desk.ask())["takeover"] == "waiting"
    assert await desk.control() == ("nobody", "waiting")
    given = await desk.given("person")
    assert given["control"] == "person" and "takeover" not in given
    fleet.one.handle.calls.clear()
    actions = {"press": PRESS, "goto": {"url": "https://example.com/"}, "snapshot": {}, "screenshot": {}, "read": {}}
    for action, body in {**actions, "request-takeover": {}}.items():
        refusal(await desk.agent.post(f"{desk.path}/{action}", json=body), 409, "person_in_control")
    assert not fleet.one.handle.calls
    assert (await desk.given("agent"))["control"] == "agent"
    assert (await desk.press()).status_code == 200


async def test_a_person_can_take_over_unasked_and_the_agent_can_still_close(desk: Desk, fleet: Fleet) -> None:
    await desk.given("person")
    assert await desk.control() == ("person", None)
    assert (await desk.agent.delete(desk.path)).json()["state"] == "closed"
    assert fleet.one.handle.released


async def test_an_action_that_takes_too_long_is_cut_short_and_not_run_again(
    desk: Desk, fleet: Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker_control, "FINISH_SECONDS", 0.05)
    fleet.one.handle.calls.clear()
    fleet.one.handle.gate = asyncio.Event()
    pressing = asyncio.create_task(desk.press())
    await until(lambda: fleet.one.handle.calls)
    queued = asyncio.create_task(desk.press())  # which waits behind it in the Gateway
    await asyncio.sleep(0.02)
    await desk.given("person")
    for one in (pressing, queued):
        refusal(await one, 409, "person_in_control")
    assert [name for name, _ in fleet.one.handle.calls].count("press") == 1


async def test_an_action_queued_behind_another_does_not_run_once_the_agent_asked(desk: Desk, fleet: Fleet) -> None:
    fleet.one.handle.gate = gate = asyncio.Event()
    fleet.one.handle.calls.clear()
    running = asyncio.create_task(desk.press())
    await until(lambda: fleet.one.handle.calls)
    queued = asyncio.create_task(desk.press())
    await asyncio.sleep(0.02)
    await desk.ask()  # which leaves the action under way to end
    gate.set()
    assert (await running).status_code == 200
    refusal(await queued, 409, "person_in_control")


@pytest.mark.parametrize(("to", "before"), [("person", "agent"), ("agent", "person")])
async def test_nobody_is_in_control_while_it_passes(
    desk: Desk, fleet: Fleet, caplog: pytest.LogCaptureFixture, to: str, before: str
) -> None:
    caplog.set_level("INFO")
    await desk.given(before)
    asked, answer = asyncio.Event(), asyncio.Event()

    async def slow(_: httpx.Request) -> httpx.Response:
        asked.set()
        await answer.wait()
        return httpx.Response(204)

    fleet.answering = slow
    passing = asyncio.create_task(desk.give(to))
    await asked.wait()
    assert await desk.control() == ("nobody", None)
    answer.set()
    assert (await passing).json()["control"] == to
    fleet.answering = None
    logged = [one.message.rpartition(" ")[2] for one in caplog.records if one.message.startswith("control of")]
    assert logged[-2:] == ["nobody", to]


async def test_a_page_that_does_not_stop_leaves_nobody_in_control_until_the_next_change(
    desk: Desk, fleet: Fleet
) -> None:
    async def refuses(request: httpx.Request) -> httpx.Response:
        fleet.answering = None
        return httpx.Response(409, json={"error": {"type": w.ERROR_TAKEOVER_REFUSED, "detail": ""}})

    for then in ("person", "agent"):
        fleet.answering = refuses
        assert "nobody has control" in refusal(await desk.give("person"), 400, "invalid_request")["message"]
        assert await desk.control() == ("nobody", None)
        refusal(await desk.press(), 409, "person_in_control")
        assert (await desk.given(then))["control"] == then
        await desk.given("agent")
    fleet.answering = refuses
    await desk.give("person")
    assert (await desk.agent.delete(desk.path)).json()["state"] == "closed"


async def test_a_worker_lost_during_a_takeover_ends_the_session(desk: Desk, fleet: Fleet) -> None:
    fleet.workers.clear()
    refusal(await desk.give("person"), 400, "invalid_request")
    await asyncio.sleep(0.1)
    refusal(await desk.agent.get(desk.path), 400, "invalid_request")


@pytest.mark.parametrize("when", ["before", "during", "refused"])
async def test_a_session_that_is_ending_is_like_one_that_has_ended(desk: Desk, fleet: Fleet, when: str) -> None:
    closing, ended = asyncio.Event(), asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response | None:
        if request.method == "DELETE":
            closing.set()
            await ended.wait()
            return None
        await closing.wait()
        if when == "refused":
            return httpx.Response(409, json={"error": {"type": w.ERROR_TAKEOVER_REFUSED, "detail": ""}})
        raise httpx.ReadError("the worker went away")

    fleet.answering = slow
    passing = [asyncio.create_task(desk.give("person"))] if when != "before" else []
    await asyncio.sleep(0.02)
    close = asyncio.create_task(desk.agent.delete(desk.path))
    await closing.wait()
    passing.append(asyncio.create_task(desk.give("person")))
    answers = [refusal(await one, 400, "invalid_request")["message"] for one in passing]
    asked = await desk.agent.post(f"{desk.path}/request-takeover")
    ended.set()
    assert (await close).json()["state"] == "closed"
    answers.append(refusal(await desk.give("person"), 400, "invalid_request")["message"])
    assert set(answers) == {c.MSG_NOT_FOR_TAKEOVER}
    if when == "before":
        assert "no open browser session" in refusal(asked, 400, "invalid_request")["message"]


async def test_control_passed_as_the_connection_to_the_worker_ends_is_refused(desk: Desk, fleet: Fleet) -> None:
    asked, answer = asyncio.Event(), asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response | None:
        fleet.answering = None
        asked.set()
        await answer.wait()
        return httpx.Response(204)

    fleet.answering = slow
    first = asyncio.create_task(desk.give("person"))
    await asked.wait()
    second = asyncio.create_task(desk.give("agent"))  # which waits for the first
    await asyncio.sleep(0.02)
    assert (await desk.agent.delete(desk.path)).json()["state"] == "closed"
    answer.set()
    await first
    assert refusal(await second, 400, "invalid_request")["message"] == c.MSG_NOT_FOR_TAKEOVER


async def test_passing_control_warns_of_a_session_that_ends_early(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Term, "warning", lambda _: "It ends soon.")
    assert (await desk.ask())["note"].endswith("control is back with the agent. It ends soon.")
    assert (await desk.given("person"))["note"] == "It ends soon."
