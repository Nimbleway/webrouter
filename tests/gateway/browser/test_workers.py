"""Sessions on the operator's own workers: which worker takes one, what it costs, and what a lost worker does."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pydantic import ValidationError
from tests.gateway.browser.conftest import MAY_BROWSE, Client, Stand, app_of, ended, opened, until
from tests.gateway.browser.fleet import FIRST, MINUTE, SECOND, Fleet, fleet
from tests.gateway.browser_worker.conftest import Worker
from tests.gateway.execution.conftest import NARROW, SET, WIDE
from tests.gateway.mcp.conftest import call, refused

from web_router.exceptions import ProviderError
from web_router.types import ExtractedDocument
from web_router.types_page import PageSnapshot, Screenshot
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.browser import constants
from web_router_gateway.browser_worker.constants import MSG_PROXY_REFUSED
from web_router_gateway.browser_worker.session import AddressRefused
from web_router_gateway.config import GatewayConfig
from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant

__all__ = ["fleet"]

URL = "https://example.com/"


async def test_a_session_runs_on_a_worker_and_is_charged_the_operators_price(
    gateway: Client, stand: Stand, fleet: Fleet
) -> None:
    fleet.one.handle.answers = {
        "snapshot": PageSnapshot(url=URL, tree='- button "Go" [ref=e1]'),
        "read": ExtractedDocument(url=URL, content=f"Hello from {FIRST}", format="text"),
        "screenshot": Screenshot(png=b"\x89PNG", width=1, height=1, url=URL),
    }
    async with gateway(browser=fleet.section()) as client:
        session = {"session_id": await opened(client)}
        went = await call(client, "browser_goto", {**session, "url": URL})
        looked = await call(client, "browser_snapshot", session)
        await call(client, "browser_click", {**session, "ref": "e1"})
        await call(client, "browser_type", {**session, "text": "hi", "ref": "e1", "submit": True})
        await call(client, "browser_press", {**session, "key": "Enter"})
        read = await call(client, "browser_read", session)
        shot = await call(client, "browser_screenshot", {**session, "full_page": True})
        stand.clock.now += 61
        closed = await call(client, "browser_close", session)
    assert went["structuredContent"]["title"] == "goto"
    assert "[ref=e1]" in looked["content"][1]["text"]
    assert "Hello" in read["structuredContent"]["documents"][0]["content"]
    assert shot["content"][1]["data"] == "iVBORw=="
    assert closed["structuredContent"] == {**session, "state": "closed"}
    asked = {name: {key: value for key, value in given.items() if value} for name, given in fleet.one.handle.calls[1:]}
    assert asked["goto"]["url"] == URL and asked["click"]["ref"] == "e1" and asked["press"] == {"key": "Enter"}
    assert asked["type"]["text"] == "hi" and asked["type"]["submit"] and asked["screenshot"]["full_page"]
    assert fleet.one.opened[0].timeout == 600 and fleet.one.handle.released == 1
    assert stand.holds() == [("settled", 2 * MINUTE)]
    assert [event.selected_backend for event in stand.events()] == ["workers"]
    assert not stand.steel.opens


async def test_a_worker_that_is_busy_or_away_is_passed_over(stand: Stand, fleet: Fleet) -> None:
    fleet.workers[SECOND] = Worker()
    _, open_session = stand.browsers(browser=fleet.section())
    sessions = [await open_session(), await open_session(NARROW)]
    assert [len(worker.opened) for worker in fleet.workers.values()] == [1, 1]
    for session in sessions:
        await session.close()


async def test_with_no_worker_free_the_open_is_refused_free_of_charge(
    stand: Stand, fleet: Fleet, caplog: pytest.LogCaptureFixture
) -> None:
    _, open_session = stand.browsers(browser=fleet.section())
    session = await open_session()
    with pytest.raises(ExecutionError) as caught:
        await open_session(NARROW)
    assert caught.value.code is ExecutionCode.GATEWAY_BUSY and "charged" not in caught.value.message
    assert f"{FIRST} refused (This worker already has a session.)" in caplog.text
    assert f"{SECOND} cannot be reached" in caplog.text
    assert ("DELETE", SECOND) not in fleet.asked
    await session.close()
    assert sorted(stand.holds()) == [("settled", 0), ("settled", MINUTE)]


async def test_an_open_waits_for_a_worker_and_the_wait_is_not_charged(
    stand: Stand, fleet: Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(constants, "WORKER_WAIT_SECONDS", 5)
    worker = fleet.workers.pop(FIRST)
    _, open_session = stand.browsers(browser=fleet.section())
    opening = asyncio.create_task(open_session())
    await until(lambda: len(fleet.asked) > 2)
    stand.clock.now += 90
    fleet.workers[FIRST] = worker
    await (await opening).close()
    assert stand.holds() == [("settled", MINUTE)]


async def test_a_stop_ends_the_wait_for_a_worker(stand: Stand, fleet: Fleet, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(constants, "WORKER_WAIT_SECONDS", 60)
    monkeypatch.setattr(constants, "WORKER_RETRY_SECONDS", 60)
    fleet.workers.clear()
    table, open_session = stand.browsers(browser=fleet.section())
    opening = asyncio.create_task(open_session())
    await until(lambda: fleet.asked)
    await asyncio.wait_for(table.aclose(), 5)
    with pytest.raises(ExecutionError):
        await opening
    assert stand.holds() == [("settled", 0)]


async def test_a_worker_whose_browser_does_not_start_leaves_the_session_to_another(stand: Stand, fleet: Fleet) -> None:
    async def fails() -> None:
        raise ProviderError("local", "no browser")

    fleet.workers[SECOND], fleet.one.opening = Worker(), fails
    _, open_session = stand.browsers(browser=fleet.section())
    await (await open_session()).close()
    assert len(fleet.workers[SECOND].opened) == 1


async def test_a_lost_worker_is_charged_only_until_it_last_answered(stand: Stand, fleet: Fleet) -> None:
    _, open_session = stand.browsers(browser=fleet.section())
    session = await open_session()
    stand.clock.now += 61
    assert session._handle is not None
    await session._handle.goto(URL)
    stand.clock.now += 120
    fleet.workers[FIRST] = Worker()  # it restarted, so it answers, but knows no such session
    await session.close()
    assert stand.holds() == [("settled", 2 * MINUTE)]
    assert session.released


async def test_a_page_the_worker_refuses_leaves_the_session_open(gateway: Client, fleet: Fleet) -> None:
    async def refuses(**_: Any) -> None:
        raise AddressRefused(MSG_PROXY_REFUSED)

    fleet.one.handle.goto = refuses  # type: ignore[method-assign]
    async with gateway(browser=fleet.section()) as client:
        session = {"session_id": await opened(client)}
        went = await call(client, "browser_goto", {**session, "url": URL})
        assert went["isError"] and f"browser_goto refused: {MSG_PROXY_REFUSED}." in went["content"][0]["text"]
        assert not (await call(client, "browser_press", {**session, "key": "Enter"})).get("isError")


async def test_one_team_cannot_hold_every_worker(stand: Stand, fleet: Fleet) -> None:
    fleet.workers[SECOND] = Worker()
    table, open_session = stand.browsers(browser=fleet.section(max_sessions_per_team=1))
    session = await open_session()
    with pytest.raises(ExecutionError, match="cannot take this call") as caught:
        await open_session(NARROW)
    assert "team" in caught.value.message and caught.value.retryable
    other = await open_session(Principal(Plane.DATA, "kidother0001", "another", None, None, frozenset()))
    await session.close()
    fleet.restart()
    await (await open_session(WIDE)).close()
    await other.close()
    assert not table._sessions


async def test_a_captcha_session_or_a_key_without_the_grant_never_reaches_a_worker(
    gateway: Client, stand: Stand, fleet: Fleet
) -> None:
    captcha = {"sites": ["example.com"], "session_usd": 0.05}
    async with gateway(browser=fleet.section(captcha=captcha)) as client:
        assert (await call(client, "browser_open", {"solve_captchas": True}))["isError"]
    narrow = Grant(SET, methods=MAY_BROWSE.methods, providers=frozenset({"steel"}))
    async with gateway(app_of(stand, narrow, browser=fleet.section())) as client:
        refused(await call(client, "browser_open", {}), "no_backend_configured")
    assert not fleet.asked


@pytest.mark.parametrize(
    "browser",
    [
        {"vendors": ["workers"]},
        {"workers": {"addresses": [FIRST], "minute_usd": 0.001}},
        {"vendors": ["workers"], "workers": {"addresses": [], "minute_usd": 0.001}},
        {"vendors": ["workers"], "workers": {"addresses": ["host:9443"], "minute_usd": 0.001}},
        {"vendors": ["workers"], "workers": {"addresses": [FIRST]}},
    ],
)
def test_workers_that_are_only_half_described_are_refused(browser: dict[str, Any]) -> None:
    whole = {"vendors": ["workers"], "workers": {"addresses": [FIRST], "minute_usd": 0.001}}
    assert GatewayConfig.model_validate({"browser": whole}).browser.workers is not None
    with pytest.raises(ValidationError):
        GatewayConfig.model_validate({"browser": browser})


async def test_a_session_ends_when_its_ten_minutes_are_over(stand: Stand, fleet: Fleet) -> None:
    _, open_session = stand.browsers(browser=fleet.section())
    session = await open_session()
    stand.clock.now += 600
    await ended(session)
    assert fleet.one.handle.released == 1
    assert stand.holds() == [("settled", 10 * MINUTE)]
