"""A person opens a link and has the agent's page, over the Gateway's own WebSocket."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import uvicorn
from tests.gateway.api.conftest import TEAM
from tests.gateway.api.test_refusals import refusal
from tests.gateway.browser.conftest import Stand, app_of
from tests.gateway.browser.desk import SESSIONS, Desk, client_of, desk
from tests.gateway.browser.fleet import Fleet, fleet, until
from tests.gateway.browser.test_rest import ONE, documented
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from web_router_gateway.auth import create_virtual_key
from web_router_gateway.browser import constants as c
from web_router_gateway.browser import worker_session
from web_router_gateway.browser_worker.constants import ERROR_TAKEOVER_REFUSED

__all__ = ["desk", "fleet"]

PICTURE = b"\xff\xd8\xffpicture"
ADDRESS = '{"url": "http://shop.example.com/", "width": 800, "height": 600}'


class FakeView:
    """A worker's live view: it shows one picture, and keeps what the person does."""

    def __init__(self) -> None:
        self.did: list[str] = []
        self.shown = 0
        self._out: asyncio.Queue[str | bytes | None] = asyncio.Queue()

    async def __aenter__(self) -> FakeView:
        self.shown += 1
        self._out = asyncio.Queue()
        for message in (ADDRESS, PICTURE):
            self._out.put_nowait(message)
        return self

    async def __aexit__(self, *_: object) -> None: ...

    async def send(self, message: str) -> None:
        self.did.append(message)

    async def __aiter__(self) -> AsyncIterator[str | bytes]:
        while (message := await self._out.get()) is not None:
            yield message

    def end(self) -> None:
        self._out.put_nowait(None)


@pytest.fixture
def view(monkeypatch: pytest.MonkeyPatch) -> FakeView:
    view = FakeView()
    monkeypatch.setattr(worker_session, "_view", lambda _url, _tls: view)
    return view


@pytest.fixture
async def socket_url(desk: Desk) -> AsyncIterator[str]:
    async with serving(desk.app) as port:
        yield f"ws://127.0.0.1:{port}/v1/browser/live-view"


@contextlib.asynccontextmanager
async def serving(app: Any) -> AsyncIterator[int]:
    server = uvicorn.Server(uvicorn.Config(app, port=0, lifespan="off", log_level="warning"))
    running = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    try:
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = True
        await running


async def link(desk: Desk) -> str:
    answer = documented(await desk.backend.post(f"{desk.path}/live-view"), "post", ONE + "/live-view")
    assert answer["seconds_left"] == 120
    return str(answer["code"])


async def started(socket: ClientConnection, **hello: str) -> dict[str, Any]:
    """The Gateway's answer to ``hello``, once the page is shown."""
    await socket.send(json.dumps(hello))
    async with asyncio.timeout(5):
        answer = json.loads(await socket.recv())
        assert (await socket.recv(), await socket.recv()) == (ADDRESS, PICTURE)
    return dict(answer)


async def closed(socket: ClientConnection) -> int | None:
    async with asyncio.timeout(5):
        with contextlib.suppress(ConnectionClosed):
            while True:
                await socket.recv()
    return socket.close_code


async def refused(url: str, hello: str | bytes) -> bool:
    async with connect(url) as socket:
        await socket.send(hello)
        return await closed(socket) == 1008


async def test_a_person_sees_and_drives_the_page_and_hands_it_back(
    desk: Desk, view: FakeView, socket_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, "web_router_gateway")
    await desk.ask()
    code, typed = await link(desk), '{"type": "paste", "text": "hunter2"}'
    async with connect(socket_url) as socket:
        answer = await started(socket, code=code)
        assert answer["seconds_left"] == 900
        assert await desk.control() == ("person", None)
        refusal(await desk.press(), 409, "person_in_control")
        await socket.send(typed)
        await until(lambda: view.did == [typed])
        await socket.send('{"type": "hand_back"}')
        assert await closed(socket) == 1000
    assert await desk.control() == ("agent", None) and view.did == [typed]
    assert not [secret for secret in (code, answer["token"], "hunter2") if secret in caplog.text]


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


@pytest.mark.parametrize("hello", ["{", "[]", "{}", '{"code": null}', '{"token": 1}', '{"code": "\\ud800"}', b"{}"])
async def test_what_is_no_link_is_refused(desk: Desk, view: FakeView, socket_url: str, hello: str | bytes) -> None:
    await link(desk)
    assert await refused(socket_url, hello) and not view.shown
    assert await desk.control() == ("agent", None)


async def test_a_connection_that_says_nothing_is_closed(socket_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("web_router_gateway.api.constants_browser.FIRST_MESSAGE_SECONDS", 0.05)
    async with connect(socket_url) as socket:
        assert await closed(socket) == 1008


async def test_nobody_has_the_page_of_a_person_who_left_until_they_connect_again(
    desk: Desk, view: FakeView, socket_url: str
) -> None:
    async with connect(socket_url) as socket:
        token = (await started(socket, code=await link(desk)))["token"]
    await until_control(desk, "nobody")
    desk.stand.clock.now += 100
    async with connect(socket_url) as again:
        assert await started(again, token=token) == {"token": token, "seconds_left": 800}
        assert await desk.control() == ("person", None)
        async with connect(socket_url) as newest:  # as a second window with the same token
            await started(newest, token=token)
            view.end()
            assert await closed(newest) == 4001
    await desk.given("agent")
    assert await refused(socket_url, json.dumps({"token": token}))


async def test_connecting_again_gives_no_more_time(desk: Desk, view: FakeView, socket_url: str) -> None:
    async with connect(socket_url) as socket:
        token = (await started(socket, code=await link(desk)))["token"]
    await until_control(desk, "nobody")
    await desk.later(100)
    async with connect(socket_url) as again:
        await started(again, token=token)
        await desk.later(c.PERSON_SECONDS - 100)
        assert await closed(again) == 4001
    assert await desk.control() == ("nobody", None)
    assert await refused(socket_url, json.dumps({"token": token}))


async def test_the_view_ends_when_the_agent_gets_the_page_back(desk: Desk, view: FakeView, socket_url: str) -> None:
    async with connect(socket_url) as socket:
        await started(socket, code=await link(desk))
        await desk.given("agent")
        assert await closed(socket) == 4001
    assert await desk.control() == ("agent", None)


async def test_a_page_that_is_not_handed_over_can_be_tried_again(
    desk: Desk, fleet: Fleet, view: FakeView, socket_url: str
) -> None:
    error = {"type": ERROR_TAKEOVER_REFUSED, "detail": "it did not stop"}

    async def refuses(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"error": error})

    fleet.answering = refuses
    async with connect(socket_url) as socket:
        await socket.send(json.dumps({"code": await link(desk)}))
        token = json.loads(await socket.recv())["token"]
        assert await closed(socket) == 4002
    fleet.answering = None
    async with connect(socket_url) as socket:
        await started(socket, token=token)


async def test_a_worker_that_cannot_be_reached_ends_the_view(
    desk: Desk, view: FakeView, socket_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fails(_self: FakeView) -> FakeView:
        raise OSError("no route")

    monkeypatch.setattr(FakeView, "__aenter__", fails)
    async with connect(socket_url) as socket:
        await socket.send(json.dumps({"code": await link(desk)}))
        assert await closed(socket) == 4001
    assert await desk.control() == ("nobody", None)


async def test_what_is_not_text_ends_the_view(desk: Desk, view: FakeView, socket_url: str) -> None:
    async with connect(socket_url) as socket:
        await started(socket, code=await link(desk))
        await socket.send(b"picture")
        assert await closed(socket) == 1003
    await until_control(desk, "nobody")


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
        assert refusal(await other.post(f"{path}/live-view"), 400, "invalid_request")["message"] == c.MSG_NO_TAKEOVER
        await own.delete(path)
    async with serving(app_of(stand, browser={"enabled": True})) as port:
        with pytest.raises(Exception, match="403"):
            await connect(f"ws://127.0.0.1:{port}/v1/browser/live-view")


async def until_control(desk: Desk, holder: str) -> None:
    async with asyncio.timeout(5):
        while (await desk.control())[0] != holder:
            await asyncio.sleep(0.01)
