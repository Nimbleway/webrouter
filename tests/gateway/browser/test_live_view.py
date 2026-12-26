"""A person opens a link and has the agent's page, over the Gateway's own WebSocket."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator

import httpx
import pytest
from starlette.websockets import WebSocket
from tests.gateway.api.test_refusals import refusal
from tests.gateway.browser.desk import Desk, desk
from tests.gateway.browser.fleet import Fleet, fleet, until
from tests.gateway.browser.viewing import (
    FakeView,
    closed,
    link,
    refused,
    socket_url,
    started,
    until_control,
    view,
)
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from web_router_gateway.browser import constants as c
from web_router_gateway.browser_worker.constants import ERROR_TAKEOVER_REFUSED, MAX_VIEWER_MESSAGE

__all__ = ["desk", "fleet", "socket_url", "view"]


async def test_a_person_sees_and_drives_the_page_and_hands_it_back(
    capfd: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture, desk: Desk, view: FakeView, socket_url: str
) -> None:
    caplog.set_level(logging.DEBUG)
    await desk.ask()
    code, typed = await link(desk), '{"type": "paste", "text": "hunter2"}'
    async with connect(socket_url) as socket:
        answer = await started(socket, code=code)
        assert answer["seconds_left"] == 900
        assert await desk.control() == ("person", None)
        refusal(await desk.press(), 409, "person_in_control")
        for message in (typed, "{"):  # the worker checks each
            await socket.send(message)
        await until(lambda: view.did == [typed, "{"])
        await socket.send('{"type": "hand_back"}')
        assert await closed(socket) == 1000
    assert await desk.control() == ("agent", None) and view.did == [typed, "{"]
    logged = capfd.readouterr().err + "".join(
        one.getMessage()
        for one in caplog.records
        if one.name != "websockets.client"  # this test's own end
    )
    assert not [secret for secret in (code, answer["token"], "hunter2") if secret in logged]


async def test_a_person_too_slow_for_the_pictures_is_told_to_connect_again(
    desk: Desk, view: FakeView, socket_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def stuck(_self: WebSocket, _data: bytes) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(c, "VIEWER_SECONDS", 0.05)
    async with connect(socket_url) as socket:
        with monkeypatch.context() as slow:
            slow.setattr(WebSocket, "send_bytes", stuck)
            await socket.send(json.dumps({"code": await link(desk)}))
            token = json.loads(await socket.recv())["token"]
            assert await closed(socket) == 1013
    await until_control(desk, "nobody")
    async with connect(socket_url) as again:
        await started(again, token=token)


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
            assert await closed(again) == 4001
            assert await desk.control() == ("person", None)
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
    @contextlib.asynccontextmanager
    async def fails(_self: FakeView) -> AsyncIterator[FakeView]:
        raise OSError("no route")
        yield view

    monkeypatch.setattr(FakeView, "connected", fails)
    async with connect(socket_url) as socket:
        await socket.send(json.dumps({"code": await link(desk)}))
        assert await closed(socket) == 4001
    assert await desk.control() == ("nobody", None)


async def test_a_worker_lost_before_the_person_has_the_page_ends_the_session(
    desk: Desk, fleet: Fleet, view: FakeView, socket_url: str
) -> None:
    async with connect(socket_url) as socket:
        await socket.send(json.dumps({"code": await link(desk)}))
        fleet.workers.clear()
        assert await closed(socket) == 4001
    await desk.ended()


async def test_what_is_not_text_ends_the_view(desk: Desk, view: FakeView, socket_url: str) -> None:
    async with connect(socket_url) as socket:
        await started(socket, code=await link(desk))
        await socket.send(b"picture")
        assert await closed(socket) == 1003
    await until_control(desk, "nobody")


async def test_too_large_a_message_ends_the_view(desk: Desk, view: FakeView, socket_url: str) -> None:
    async with connect(socket_url) as socket:
        await started(socket, code=await link(desk))
        with contextlib.suppress(ConnectionClosed):  # refused before all of it was sent
            await socket.send("a" * (MAX_VIEWER_MESSAGE + 1))
        assert await closed(socket) in (1009, 1006)  # the code can be lost with what was still being sent
    await until_control(desk, "nobody")
    assert view.did == []
