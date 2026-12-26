"""Who gets a link to an agent's page, and how long it works."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from tests.gateway.api.conftest import TEAM
from tests.gateway.api.test_refusals import refusal
from tests.gateway.browser.conftest import Stand, app_of
from tests.gateway.browser.desk import SESSIONS, Desk, client_of, desk
from tests.gateway.browser.fleet import Fleet, fleet
from tests.gateway.browser.test_rest import documented
from tests.gateway.browser.viewing import (
    FakeView,
    closed,
    link,
    refused,
    serving,
    socket_url,
    started,
    view,
)
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from web_router_gateway.auth import create_virtual_key
from web_router_gateway.browser import constants as c
from web_router_gateway.browser.control import Control
from web_router_gateway.browser.live_view import LiveView

__all__ = ["desk", "fleet", "socket_url", "view"]


async def test_a_link_works_once_and_only_the_newest_and_only_in_time(
    desk: Desk, view: FakeView, socket_url: str
) -> None:
    old, code = await link(desk), await link(desk)
    assert await refused(socket_url, json.dumps({"code": old}))
    async with connect(socket_url) as socket:
        await started(socket, code=code)
        assert await refused(socket_url, json.dumps({"code": code}))
    late = await link(desk)
    desk.stand.clock.now += c.LINK_SECONDS
    assert await refused(socket_url, json.dumps({"code": late}))


async def test_a_link_to_a_session_that_is_ending_is_refused(
    desk: Desk, fleet: Fleet, view: FakeView, socket_url: str
) -> None:
    closing, ended = asyncio.Event(), asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response | None:
        if request.method == "DELETE":
            closing.set()
            await ended.wait()
        return None

    fleet.answering, code = slow, await link(desk)
    close = asyncio.create_task(desk.agent.delete(desk.path))
    await closing.wait()
    assert await refused(socket_url, json.dumps({"code": code})) and not view.shown
    refusal(await desk.backend.post(f"{desk.path}/live-view"), 400, "invalid_request")
    ended.set()
    assert (await close).json()["state"] == "closed"


@pytest.mark.parametrize("hello", ["{", "[1]", "{}", '{"code": null}', '{"token": 1}', '{"code": "\\ud800"}', b"{}"])
async def test_what_is_no_link_is_refused(desk: Desk, view: FakeView, socket_url: str, hello: str | bytes) -> None:
    await link(desk)
    assert await refused(socket_url, hello) and not view.shown
    assert await desk.control() == ("agent", None)


async def test_a_connection_that_says_nothing_is_closed(socket_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("web_router_gateway.api.constants_browser.FIRST_MESSAGE_SECONDS", 0.05)
    async with connect(socket_url) as socket:
        assert await closed(socket) == 1008


async def test_only_so_many_connections_may_be_about_to_say_which_link_they_open(
    desk: Desk, view: FakeView, socket_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("web_router_gateway.api.constants_browser.MOST_UNOPENED", 1)
    code = await link(desk)
    async with connect(socket_url) as socket:
        with pytest.raises(InvalidStatus, match="403"):
            await connect(socket_url)
        await started(socket, code=code)
        assert await refused(socket_url, "{}")  # one that opened its link is not one of them


async def test_a_request_that_ran_out_unnoticed_does_not_end_the_link_of_who_opens_it() -> None:
    async def tell(_change: str) -> None: ...

    now = [0.0]
    control = Control("worker", tell, lambda: now[0])
    live = LiveView("worker", control, FakeView().connected, lambda: now[0])
    control.ask_for_person()
    now[0] = c.WAITING_SECONDS
    token = live.start(live.link())
    assert token and control.state()[0] == "agent" and live.allows(token)


async def test_a_backend_lists_its_teams_sessions_and_only_it_makes_links(
    desk: Desk, stand: Stand, view: FakeView
) -> None:
    await desk.ask()
    listed = documented(await desk.backend.get(SESSIONS), "get", SESSIONS)["sessions"]
    session = desk.path.rpartition("/")[2]
    assert [(one["session_id"], one["control"], one["takeover"]) for one in listed] == [(session, "nobody", "waiting")]
    for path, ask in ((SESSIONS, desk.agent.get), (f"{desk.path}/live-view", desk.agent.post)):
        refusal(await ask(path), 403, "method_not_allowed")


async def test_another_teams_backend_sees_no_session_and_makes_no_link(stand: Stand, fleet: Fleet) -> None:
    agent, other = (create_virtual_key(stand.rig.engine, team=team) for team in (TEAM, "other"))
    app = app_of(stand, browser=fleet.section(takeover_keys=[agent.kid, other.kid]))
    async with client_of(app, agent.token) as own, client_of(app, other.token) as stranger:
        path = f"{SESSIONS}/{(await own.post(SESSIONS)).json()['session_id']}"
        for client in (own, stranger):  # also a key's own session is none that it takes over
            assert (await client.get(SESSIONS)).json()["sessions"] == []
            refusal(await client.post(f"{path}/live-view"), 400, "invalid_request")
        await own.delete(path)


async def test_a_vendors_session_has_no_live_view_and_without_listed_keys_there_is_no_socket(stand: Stand) -> None:
    agent, backend = (create_virtual_key(stand.rig.engine, team=TEAM) for _ in range(2))
    app = app_of(stand, browser={"enabled": True, "takeover_keys": [backend.kid]})
    async with client_of(app, agent.token) as own, client_of(app, backend.token) as other:
        path = f"{SESSIONS}/{(await own.post(SESSIONS)).json()['session_id']}"
        assert (await other.get(SESSIONS)).json()["sessions"] == []
        assert refusal(await other.post(f"{path}/live-view"), 400, "invalid_request")["message"] == c.MSG_NO_TAKEOVER
        await own.delete(path)
    async with serving(app_of(stand, browser={"enabled": True})) as port:
        with pytest.raises(Exception, match="403"):
            await connect(f"ws://127.0.0.1:{port}/v1/browser/live-view")
