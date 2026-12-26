"""Who controls a session on the operator's own workers: its agent, a person or nobody, and which key may change it."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from tests.gateway.api.conftest import TEAM
from tests.gateway.api.test_refusals import refusal
from tests.gateway.browser.conftest import Client, Stand, app_of
from tests.gateway.browser.fleet import Fleet, fleet, until
from tests.gateway.browser.test_rest import ONE, documented
from tests.gateway.mcp.conftest import call, listed

from web_router_gateway.auth import create_virtual_key
from web_router_gateway.browser import constants as c
from web_router_gateway.browser_worker import constants as w
from web_router_gateway.browser_worker import control as worker_control
from web_router_gateway.browser_worker.link import Link

__all__ = ["fleet"]

SESSIONS = "/v1/browser/sessions"
PRESS = {"key": "Enter"}


@dataclass
class Desk:
    """An open session with its agent, and the backend whose key may take it over."""

    agent: httpx.AsyncClient
    backend: httpx.AsyncClient
    path: str
    app: Any

    async def give(self, to: str) -> httpx.Response:
        return await self.backend.post(f"{self.path}/control", json={"to": to})

    async def given(self, to: str) -> dict[str, Any]:
        return documented(await self.give(to), "post", ONE + "/control")

    async def ask(self) -> dict[str, Any]:
        return documented(await self.agent.post(f"{self.path}/request-takeover"), "post", ONE + "/request-takeover")

    async def control(self) -> tuple[str, str | None]:
        status = documented(await self.agent.get(self.path), "get", ONE)
        return status["control"], status.get("takeover")

    async def press(self) -> httpx.Response:
        return await self.agent.post(f"{self.path}/press", json=PRESS)


def client_of(app: Any, token: str) -> httpx.AsyncClient:
    headers = {"Authorization": f"Bearer {token}"}
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gateway", headers=headers)


async def later(stand: Stand, seconds: float) -> None:
    """Let ``seconds`` pass, a minute at a time so that the session holds its next minutes in time."""
    for step in [60] * int(seconds // 60) + [seconds % 60]:
        stand.clock.now += step
        await asyncio.sleep(0.03)


@pytest.fixture
async def desk(stand: Stand, fleet: Fleet, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Desk]:
    async def connects(*_: object) -> None:
        """In place of a person's own connection to a real browser."""

    monkeypatch.setattr(Link, "to_person", connects)
    monkeypatch.setattr(worker_control, "idle", connects)
    agent, backend = (create_virtual_key(stand.rig.engine, team=TEAM) for _ in range(2))
    app = app_of(stand, browser=fleet.section(max_minutes=60, takeover_keys=[backend.kid]))
    async with client_of(app, agent.token) as one, client_of(app, backend.token) as other:
        path = f"{SESSIONS}/{(await one.post(SESSIONS)).json()['session_id']}"
        yield Desk(one, other, path, app)
        await one.delete(path)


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
    await desk.given("person")
    if to == "person":  # who keeps it until their time is up, which leaves nobody in control
        await later(stand, c.PERSON_SECONDS)
        assert await desk.control() == ("nobody", None)
    else:
        await later(stand, c.IDLE_SECONDS + 10)
        await desk.given("agent")
    await later(stand, c.IDLE_SECONDS - 10)
    assert (await desk.agent.get(desk.path)).status_code == 200
    await later(stand, 11)
    await asyncio.sleep(0.1)
    refusal(await desk.agent.get(desk.path), 400, "invalid_request")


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


async def test_only_a_listed_key_of_the_same_team_passes_control(stand: Stand, fleet: Fleet) -> None:
    engine = stand.rig.engine
    agent, plain, stranger = (create_virtual_key(engine, team=team) for team in (TEAM, TEAM, "other"))
    app = app_of(stand, browser=fleet.section(takeover_keys=[agent.kid, stranger.kid]))
    clients = [client_of(app, key.token) for key in (agent, plain, stranger)]
    path = f"{SESSIONS}/{(await clients[0].post(SESSIONS)).json()['session_id']}"
    own, unlisted, other_team = [await one.post(f"{path}/control", json={"to": "person"}) for one in clients]
    unknown = await clients[2].post(f"{SESSIONS}/nothing/control", json={"to": "person"})
    refusal(unlisted, 403, "method_not_allowed")
    answers = [refusal(one, 400, "invalid_request")["message"] for one in (own, other_team, unknown)]
    assert len(set(answers)) == 1
    read, no_session = [await clients[2].get(one) for one in (path, f"{SESSIONS}/nothing")]
    assert read.status_code == 400 and read.json()["error"]["message"] == no_session.json()["error"]["message"]
    assert (await clients[0].get(path)).json()["control"] == "agent"
    refusal(await clients[1].get(path), 400, "invalid_request")
    await clients[0].delete(path)


async def test_a_listed_key_reads_a_session_but_does_not_drive_or_close_it(desk: Desk) -> None:
    assert (await desk.backend.get(desk.path)).json()["control"] == "agent"
    refusal(await desk.backend.post(f"{desk.path}/press", json=PRESS), 400, "invalid_request")
    refusal(await desk.backend.post(f"{desk.path}/request-takeover"), 400, "invalid_request")
    refusal(await desk.backend.delete(desk.path), 400, "invalid_request")
    refusal(await desk.give("nobody"), 400, "invalid_request")


async def test_the_agent_asks_over_mcp_and_cannot_pass_control_there(desk: Desk) -> None:
    session = {"session_id": desk.path.rpartition("/")[2]}
    assert "browser_request_takeover" in await listed(desk.agent)
    asked = await call(desk.agent, "browser_request_takeover", session)
    assert asked["structuredContent"]["takeover"] == "waiting"
    assert (await call(desk.agent, "browser_snapshot", session))["isError"]
    assert "browser_control" not in await listed(desk.backend)
    passed = await call(desk.backend, "browser_control", {**session, "to": "person"})
    assert "error" in passed or passed["isError"]
    assert await desk.control() == ("nobody", "waiting")


async def test_with_no_listed_key_or_on_a_vendors_session_nobody_can_be_asked(
    gateway: Client, stand: Stand, fleet: Fleet
) -> None:
    async with gateway(browser=fleet.section()) as client:
        assert "browser_request_takeover" not in await listed(client)
        path = f"{SESSIONS}/{(await client.post(SESSIONS)).json()['session_id']}"
        refusal(await client.post(f"{path}/request-takeover"), 400, "invalid_request")
        assert (await client.get(path)).json()["control"] == "agent"
        await client.delete(path)
    backend = create_virtual_key(stand.rig.engine, team=TEAM)
    app = app_of(stand, browser={"enabled": True, "takeover_keys": [backend.kid]})
    async with gateway(app) as client, client_of(app, backend.token) as other:
        path = f"{SESSIONS}/{(await client.post(SESSIONS)).json()['session_id']}"
        for asked in (
            await client.post(f"{path}/request-takeover"),
            await other.post(f"{path}/control", json={"to": "person"}),
        ):
            assert refusal(asked, 400, "invalid_request")["message"] == c.MSG_NO_TAKEOVER
        await client.delete(path)
