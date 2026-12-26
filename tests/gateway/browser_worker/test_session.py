"""How the one session ends, and where its page may go."""

from __future__ import annotations

import asyncio
from unittest.mock import PropertyMock

import pytest

from tests.gateway.browser_worker.conftest import HERE, Worker
from web_router.exceptions import BrowserActionError, NavigationError, PageClosedError
from web_router.mcp.navigation import NavigationGuard
from web_router_gateway.browser_worker import session as session_module
from web_router_gateway.browser_worker.link import Link


async def test_a_closed_session_releases_its_browser_and_ends_the_worker(worker: Worker) -> None:
    await worker.start()

    first, second = await asyncio.gather(worker.client.delete(HERE), worker.client.delete(HERE))

    assert (first.status_code, second.status_code) == (204, 204)
    assert (worker.handle.released, worker.finished.is_set()) == (1, True)


async def test_a_session_ends_by_itself_when_its_time_runs_out(worker: Worker) -> None:
    await worker.start(timeout=0.05)

    await asyncio.wait_for(worker.finished.wait(), 5)

    assert worker.handle.released == 1


async def test_a_lost_page_ends_the_session(worker: Worker) -> None:
    await worker.start()
    worker.handle.raises = PageClosedError("local", "session", "click", "gone")

    answer = await worker.post(f"{HERE}/snapshot")

    assert (answer.status_code, answer.json()["error"]["type"]) == (422, "PageClosedError")
    assert (worker.handle.released, worker.finished.is_set()) == (1, True)


@pytest.mark.parametrize("raises", [BrowserActionError("local", "session", "read", "no answer"), TimeoutError()])
async def test_a_page_the_agent_cannot_connect_to_again_ends_the_session(
    worker: Worker, monkeypatch: pytest.MonkeyPatch, raises: Exception
) -> None:
    await worker.start()
    monkeypatch.setattr(Link, "cut", PropertyMock(return_value=True))
    worker.handle.raises = raises

    answer = await worker.post(f"{HERE}/click", {"ref": "e1"})

    assert (answer.status_code, answer.json()["error"]["type"]) == (422, "PageClosedError")
    assert [name for name, _ in worker.handle.calls] == ["read"], "it connects before it acts"
    assert (worker.handle.released, worker.finished.is_set()) == (1, True)


async def test_a_session_closed_while_it_opens_is_released_once_it_is_there(worker: Worker) -> None:
    opening = asyncio.Event()
    worker.opening = opening.wait
    opened = asyncio.create_task(worker.post(HERE, {"timeout": 60}))
    while not worker.opened:
        await asyncio.sleep(0)
    closed = asyncio.create_task(worker.client.delete(HERE))
    await asyncio.sleep(0.01)
    assert not worker.finished.is_set()

    opening.set()
    answer, _ = await asyncio.gather(opened, closed)

    assert answer.status_code == 503, "it opened nothing the caller can use"
    assert (worker.handle.released, worker.finished.is_set()) == (1, True)


async def test_a_browser_that_never_starts_ends_with_its_time(worker: Worker, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "RELEASE_SECONDS", 0.05)
    worker.opening = asyncio.Event().wait

    opened = asyncio.create_task(worker.post(HERE, {"timeout": 0.05}))
    while not worker.opened:
        await asyncio.sleep(0)
    answers = await asyncio.wait_for(asyncio.gather(opened, worker.post(f"{HERE}/read")), 5)

    assert [(a.status_code, a.json()["error"]["type"]) for a in answers] == [(503, "BrowserNotOpened")] * 2
    assert worker.finished.is_set()


async def test_a_session_whose_open_was_given_up_on_can_still_be_closed(worker: Worker) -> None:
    opening = asyncio.Event()
    worker.opening = opening.wait
    given_up = asyncio.create_task(worker.post(HERE, {"timeout": 60}))
    while not worker.opened:
        await asyncio.sleep(0)
    given_up.cancel()
    await asyncio.wait([given_up])
    opening.set()

    assert (await worker.client.delete(HERE)).status_code == 204
    assert (worker.handle.released, worker.finished.is_set()) == (1, True)


@pytest.mark.parametrize("stuck", [True, False], ids=["never returns", "fails"])
async def test_a_browser_that_will_not_close_still_ends_the_worker(
    worker: Worker, monkeypatch: pytest.MonkeyPatch, stuck: bool
) -> None:
    async def release() -> None:
        if stuck:
            await asyncio.Event().wait()
        raise OSError("no such process")

    monkeypatch.setattr(session_module, "RELEASE_SECONDS", 0.05)
    monkeypatch.setattr(worker.handle, "release", release)
    await worker.start()

    assert (await asyncio.wait_for(worker.client.delete(HERE), 5)).status_code == 204
    assert worker.finished.is_set()


async def test_actions_run_one_at_a_time(worker: Worker) -> None:
    await worker.start()
    worker.handle.gate = asyncio.Event()
    both = asyncio.gather(worker.post(f"{HERE}/snapshot"), worker.post(f"{HERE}/read"))
    await asyncio.sleep(0.05)
    assert len(worker.handle.calls) == 1

    worker.handle.gate.set()
    await both

    assert len(worker.handle.calls) == 2


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:9333/json", "http://10.0.0.1/", "http://169.254.169.254/", "file:///etc/passwd"]
)
async def test_a_refused_address_never_reaches_the_browser(worker: Worker, url: str) -> None:
    await worker.start()

    answer = await worker.post(f"{HERE}/goto", {"url": url})

    assert (answer.status_code, answer.json()["error"]["type"]) == (403, "AddressRefused")
    assert "WEB_ROUTER_" not in answer.json()["error"]["detail"], "a worker has no such setting"
    assert worker.handle.calls == []


@pytest.mark.parametrize("failed", [True, False])
async def test_an_action_that_led_to_a_refused_address_is_refused(
    worker: Worker, monkeypatch: pytest.MonkeyPatch, failed: bool
) -> None:
    async def settle(_guard: object) -> str:
        return "not there"

    monkeypatch.setattr(NavigationGuard, "settle", settle)
    await worker.start()
    if failed:
        worker.handle.raises = NavigationError("local", "session", "click", "aborted")

    answer = await worker.post(f"{HERE}/click", {"ref": "e1"})

    assert (answer.status_code, answer.json()["error"]) == (403, {"type": "AddressRefused", "detail": "not there"})
