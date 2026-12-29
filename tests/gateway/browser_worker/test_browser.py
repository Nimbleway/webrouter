"""How a session holds on to its browser: its switches, its connection, and a page that crashes or never answers."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests.gateway.browser_worker.conftest import HERE, Worker
from web_router import AsyncWebRouter
from web_router.exceptions import BrowserActionError
from web_router.types_page import PageState, Viewport
from web_router_gateway.browser_worker import session as session_module
from web_router_gateway.browser_worker.actions import OpenSession
from web_router_gateway.browser_worker.browser import browser_opener


def fake_page() -> MagicMock:
    page = MagicMock(url="https://example.com/")
    page.context.route = page.context.route_web_socket = AsyncMock()
    return page


def fire(page: MagicMock, event: str) -> None:
    [listener] = [call.args[1] for call in page.on.call_args_list if call.args[0] == event]
    listener(page)


async def test_every_browser_starts_behind_the_proxy_with_no_way_around_it(monkeypatch: pytest.MonkeyPatch) -> None:
    started = AsyncMock()
    monkeypatch.setattr(AsyncWebRouter, "open_browser", started)
    viewport = Viewport(width=800, height=600)

    await browser_opener("http://egress:4750")(OpenSession(timeout=60, viewport=viewport))

    [call] = started.await_args_list
    switches = call.kwargs.pop("provider_options")
    assert (call.args, call.kwargs) == (("local",), {"timeout": 60, "viewport": viewport})
    assert {
        "proxy-server": "http://egress:4750",
        "proxy-bypass-list": "<-loopback>",
        "webrtc-ip-handling-policy": "disable_non_proxied_udp",
    }.items() <= switches.items()


@pytest.mark.parametrize("event", ["crash", "close"])
async def test_a_page_is_guarded_from_the_start_and_its_loss_ends_the_session(worker: Worker, event: str) -> None:
    await worker.start()
    page = fake_page()
    assert worker.handle.connected is not None
    await worker.handle.connected(page)
    assert page.context.route.await_count == 2, "requests and web sockets"
    worker.handle.gate, worker.handle.raises = asyncio.Event(), BrowserActionError("local", "s", "click", "it is gone")
    acting = asyncio.create_task(worker.post(f"{HERE}/click", {"ref": "e1"}))
    while not worker.handle.calls:
        await asyncio.sleep(0)

    fire(page, event)
    worker.handle.gate.set()

    assert (await acting).json()["error"] == {"type": "PageClosedError", "detail": "it is gone"}
    assert (worker.handle.released, worker.finished.is_set()) == (1, True)


async def test_a_session_closes_a_tab_that_opens_at_a_private_address(worker: Worker) -> None:
    await worker.start()
    page, tab = fake_page(), MagicMock(url="http://10.0.0.1/", close=AsyncMock())
    assert worker.handle.connected is not None
    await worker.handle.connected(page)

    [opened] = [call.args[1] for call in page.context.on.call_args_list if call.args[0] == "page"]
    await opened(tab)

    tab.close.assert_awaited_once()


async def test_a_browser_that_cannot_be_driven_never_opens_and_says_why(
    worker: Worker, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    page = fake_page()

    async def snapshot() -> None:
        assert worker.handle.connected is not None
        await worker.handle.connected(page)
        raise BrowserActionError("local", "session", "snapshot", "could not connect")

    async def release() -> None:
        worker.handle.released += 1
        fire(page, "close")  # as Chromium does when the worker itself closes it

    monkeypatch.setattr(worker.handle, "snapshot", snapshot, raising=False)
    monkeypatch.setattr(worker.handle, "release", release)

    answer = await worker.post(HERE, {"timeout": 60})

    assert (answer.status_code, answer.json()["error"]["type"]) == (503, "BrowserNotOpened")
    assert "could not connect" in answer.json()["error"]["detail"]
    assert (worker.handle.released, worker.finished.is_set()) == (1, True)
    assert "did not close cleanly" not in caplog.text


async def test_a_page_that_never_answers_fails_the_action_and_frees_the_next(
    worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "ACTION_GRACE_SECONDS", 0.05)
    await worker.start()
    worker.handle.gate = asyncio.Event()

    answer = await asyncio.wait_for(worker.post(f"{HERE}/click", {"ref": "e1", "timeout": 0.05}), 5)
    worker.handle.gate = None

    assert (answer.status_code, answer.json()["error"]["type"]) == (422, "BrowserActionTimeoutError")
    assert (await worker.post(f"{HERE}/read")).status_code == 200


async def test_typing_and_submitting_may_each_take_the_whole_timeout(
    worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "ACTION_GRACE_SECONDS", 0.05)
    await worker.start()
    worker.handle.gate = asyncio.Event()
    asyncio.get_running_loop().call_later(0.45, worker.handle.gate.set)

    answer = await worker.post(f"{HERE}/type", {"ref": "e1", "text": "x", "submit": True, "timeout": 0.3})

    assert answer.status_code == 200


async def test_an_action_that_never_ends_on_a_refused_address_says_so(
    worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    checks = iter([None, "not there"])  # before the action, and after it

    async def settle(_guard: object, **_: object) -> str | None:
        return next(checks)

    monkeypatch.setattr(session_module, "ACTION_GRACE_SECONDS", 0.05)
    monkeypatch.setattr(session_module.NavigationGuard, "settle", settle)
    await worker.start()
    worker.handle.gate = asyncio.Event()

    answer = await asyncio.wait_for(worker.post(f"{HERE}/click", {"ref": "e1", "timeout": 0.05}), 5)

    assert (answer.status_code, answer.json()["error"]["detail"]) == (403, "not there")


async def test_a_page_that_cannot_be_checked_in_time_ends_the_session(
    worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def settle(_guard: object, **_: object) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(session_module, "SETTLE_SECONDS", 0.05)
    monkeypatch.setattr(session_module.NavigationGuard, "settle", settle)
    await worker.start()

    answer = await asyncio.wait_for(worker.post(f"{HERE}/read"), 5)

    assert (answer.status_code, answer.json()["error"]["type"]) == (422, "PageClosedError")
    assert (worker.handle.released, worker.finished.is_set()) == (1, True)


@pytest.mark.parametrize("fails", [True, False])
async def test_half_a_character_from_a_page_does_not_break_the_answer(
    worker: Worker, monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    async def read(**_: Any) -> PageState:
        if fails:
            raise BrowserActionError("local", "session", "read", "x\ud800y")
        return PageState(url="https://example.com/", title="x\ud800y")

    await worker.start()
    monkeypatch.setattr(worker.handle, "read", read, raising=False)

    answer = await worker.post(f"{HERE}/read")

    assert (answer.json()["error"]["detail"] if fails else answer.json()["title"]) == "x?y"
