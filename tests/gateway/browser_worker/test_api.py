"""What the worker answers to each request, and what the browser is asked for it."""

from __future__ import annotations

from typing import Any

import pytest

from tests.gateway.browser_worker.conftest import HERE, OTHER, Worker
from web_router.exceptions import BrowserActionError, ProviderError, StaleElementError

ACTIONS: dict[str, dict[str, Any]] = {
    "goto": {"url": "https://example.com", "wait_until": "load", "timeout": 5.0},
    "snapshot": {"max_chars": 100, "timeout": 5.0},
    "click": {"ref": "e1", "selector": None, "timeout": 5.0},
    "type": {"text": "hi", "ref": None, "selector": "#q", "submit": True, "timeout": 5.0},
    "press": {"key": "Enter"},
    "screenshot": {"full_page": True, "timeout": 5.0},
    "read": {"format": "html", "timeout": 5.0},
}


@pytest.mark.parametrize("name", ACTIONS)
async def test_an_action_reaches_the_browser_with_the_arguments_sent(worker: Worker, name: str) -> None:
    await worker.start()

    answer = await worker.post(f"{HERE}/{name}", ACTIONS[name])

    assert (answer.status_code, answer.json()["title"]) == (200, name)
    assert worker.handle.calls == [(name, ACTIONS[name])]


async def test_the_browser_opens_as_asked_and_health_says_the_worker_is_taken(worker: Worker) -> None:
    assert (await worker.client.get("/healthz")).status_code == 200

    await worker.post(HERE, {"timeout": 60, "viewport": {"width": 800, "height": 600}})

    [request] = worker.opened
    assert request.viewport is not None
    assert (request.timeout, request.viewport.width, request.viewport.height) == (60, 800, 600)
    assert (await worker.client.get("/healthz")).status_code == 503


async def test_a_second_session_is_refused(worker: Worker) -> None:
    await worker.start()

    answer = await worker.post(OTHER, {"timeout": 60})

    assert (answer.status_code, answer.json()["error"]["type"]) == (409, "WorkerBusy")
    assert len(worker.opened) == 1


async def test_another_sessions_id_reaches_nothing(worker: Worker) -> None:
    before = await worker.client.delete(HERE)
    await worker.start()
    answers = [before, await worker.post(f"{OTHER}/snapshot"), await worker.client.delete(OTHER)]

    assert [(a.status_code, a.json()["error"]["type"]) for a in answers] == [(404, "NoSuchSession")] * 3
    assert (worker.handle.calls, worker.handle.released) == ([], 0)


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (HERE, {}),
        (HERE, {"timeout": 0}),
        (HERE, {"timeout": 1e300}),
        (HERE, {"timeout": 60, "headless": False}),
        (f"{HERE}/goto", {}),
        (f"{HERE}/goto", {"url": "https://example.com", "timeout": -1}),
        (f"{HERE}/press", {"key": "Enter", "times": 2}),
        (f"{HERE}/snapshot", []),
    ],
)
async def test_a_malformed_body_is_refused_before_the_browser(worker: Worker, path: str, body: Any) -> None:
    if path != HERE:
        await worker.start()
    opened = len(worker.opened)

    answer = await worker.post(path, body)

    assert (answer.status_code, answer.json()["error"]["type"]) == (400, "BadRequest")
    assert (worker.handle.calls, len(worker.opened)) == ([], opened)


async def test_a_malformed_body_is_not_quoted_back(worker: Worker) -> None:
    await worker.start()

    answer = await worker.post(f"{HERE}/type", {"text": ["hunter22"]})

    assert answer.json()["error"]["detail"] == "text: Input should be a valid string"


async def test_a_wrong_method_says_which_are_right(worker: Worker) -> None:
    answer = await worker.client.put(HERE)

    assert (answer.status_code, answer.json()["error"]["type"]) == (405, "NoSuchRoute")
    assert set(answer.headers["allow"].split(", ")) == {"POST"}


@pytest.mark.parametrize("number", ["Infinity", "NaN"])
async def test_a_time_that_is_no_real_number_is_refused(worker: Worker, number: str) -> None:
    answer = await worker.client.post(HERE, content=f'{{"timeout": {number}}}')

    assert (answer.status_code, worker.opened) == (400, [])


@pytest.mark.parametrize(
    ("path", "kind"),
    [("/session/short", "NoSuchSession"), (f"{HERE}/evaluate", "NoSuchRoute"), ("/healthz/", "NoSuchRoute")],
)
async def test_a_path_that_names_no_session_or_action_is_not_found(worker: Worker, path: str, kind: str) -> None:
    if path == f"{HERE}/evaluate":
        await worker.start()

    answer = await worker.post(path, {"timeout": 60})

    assert (answer.status_code, answer.json()["error"]["type"]) == (404, kind)
    assert worker.handle.calls == []


@pytest.mark.parametrize(
    ("raised", "status", "kind", "detail"),
    [
        (StaleElementError("local", "session", "click", "gone"), 422, "StaleElementError", "gone"),
        (BrowserActionError("local", "session", "click", "no"), 422, "BrowserActionError", "no"),
        (ValueError("pass one of ref= or selector="), 400, "BadRequest", "pass one of ref= or selector="),
    ],
)
async def test_a_failed_action_says_which_error_it_was(
    worker: Worker, raised: Exception, status: int, kind: str, detail: str
) -> None:
    await worker.start()
    worker.handle.raises = raised

    answer = await worker.post(f"{HERE}/click", {"ref": "e1"})

    assert (answer.status_code, answer.json()) == (status, {"error": {"type": kind, "detail": detail}})
    assert not worker.finished.is_set()


async def test_a_browser_that_does_not_start_ends_the_worker(worker: Worker) -> None:
    async def fail() -> None:
        raise ProviderError("local", "no browser")

    worker.opening = fail
    answer = await worker.post(HERE, {"timeout": 60})

    assert (answer.status_code, answer.json()["error"]["type"]) == (503, "BrowserNotOpened")
    assert worker.finished.is_set()
