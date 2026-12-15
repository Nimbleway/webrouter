"""Anchor browse provider tests, over Perform Web Task.

The recorded payloads below are the shapes live tasks returned on 2026-12-10,
with made-up ids and nothing else changed: a task that answered, one
asked for a schema, one whose model Anchor does not offer, and one whose session
was ended mid-run. Those same tasks showed the three things this provider is
built around:

- ``COMPLETED`` only means the workflow ran. A failed agent, an unknown model
  and a session ended mid-run all came back ``COMPLETED``, with ``result.status``
  set to ``error``.
- The session Anchor opens for a task was still ``running`` 15 seconds after
  the task completed, so the provider ends it.
- There is no endpoint to stop a task, and ending its session stopped one
  within seconds, so that is how a task is cancelled.

The live tests at the bottom are the checks that confirm the mapping.
"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx
import pytest

from web_router.exceptions import ProviderError, UnsupportedParameterError
from web_router.providers import base
from web_router.providers.anchor_browse import AnchorBrowseProvider
from web_router.types import BrowseRequest

KEY = "test-key"
WORKFLOW = "100001"
SESSION = "00000000-0000-4000-8000-000000000001"
TASK = "What is the main heading (h1) of this page? Answer with the heading text only."
START = "https://example.com"
SCHEMA = {"type": "object", "properties": {"heading": {"type": "string"}}, "required": ["heading"]}

STARTED = {"status": "running", "workflow_id": WORKFLOW, "data": {"status": "running", "workflow_id": WORKFLOW}}


def _status(status: str, **fields: Any) -> dict[str, Any]:
    """A status-call answer: Anchor repeats ``data``'s fields at the top level."""
    data = {"status": status, "sessionId": SESSION, "tags": [], **fields}
    return {**data, "data": data}


def _result(status: str, result: str, **fields: Any) -> dict[str, Any]:
    return {
        "status": status,
        "result": result,
        "usage": {"inputTokens": 19531, "outputTokens": 321},
        "agents": [{"agent": "browser-use", "model": "gpt-5.6-luna", "provider": "openai", "steps": 2}],
        "steps": 3,
        **fields,
    }


RUNNING = _status("RUNNING")
ANSWERED = _status("COMPLETED", result=_result("success", "Example Domain"))
SCHEMA_ANSWERED = _status("COMPLETED", result=_result("success", '{"heading": "Example Domain"}'))
BAD_MODEL = _status(
    "COMPLETED",
    result=_result("error", "Model 'no-such-model' is not available.", error="Model 'no-such-model' is not available."),
)
SESSION_ENDED = _status(
    "COMPLETED",
    result=_result(
        "error", "Session termination requested through API", error="Session termination requested through API"
    ),
)
WORKFLOW_FAILED = _status("FAILED", error="Workflow crashed")


class _Anchor:
    """A recorded Anchor API: answers each call from a script and remembers what it was sent."""

    def __init__(self, polled: list[dict[str, Any]] | None = None, end_status: int = 200) -> None:
        self.polled = polled or [ANSWERED]
        self.end_status = end_status
        self.calls: list[tuple[str, str]] = []
        self.bodies: list[dict[str, Any]] = []
        self.headers: list[httpx.Headers] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.raw_path.decode()))
        self.headers.append(request.headers)
        if request.method == "DELETE":
            return httpx.Response(self.end_status, json={"data": {"status": "success"}})
        if request.method == "POST":
            self.bodies.append(json.loads(request.content))
            return httpx.Response(200, json=STARTED)
        return httpx.Response(200, json=self.polled.pop(0) if len(self.polled) > 1 else self.polled[0])


STATUS_PATH = f"/v1/tools/perform-web-task/{WORKFLOW}/status"
START_CALL = ("POST", "/v1/tools/perform-web-task")
POLL_CALL = ("GET", STATUS_PATH)
END_SESSION = ("DELETE", f"/v1/sessions/{SESSION}")


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _asleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(base.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(base.asyncio, "sleep", _asleep)


@pytest.fixture
def key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANCHOR_API_KEY", KEY)


def _provider(api: _Anchor) -> AnchorBrowseProvider:
    return AnchorBrowseProvider(transport=httpx.MockTransport(api))


# -- What gets sent ----------------------------------------------------------


@pytest.mark.usefixtures("key")
def test_the_task_is_the_prompt_and_each_option_has_its_own_field() -> None:
    api = _Anchor()

    _provider(api).submit(BrowseRequest(task=TASK, start_url=START, output_schema=SCHEMA, max_steps=5))

    assert api.bodies == [{"prompt": TASK, "url": START, "output_schema": SCHEMA, "max_steps": 5, "async": True}]
    assert api.headers[0]["anchor-api-key"] == KEY


@pytest.mark.usefixtures("key")
def test_a_task_with_no_options_sends_only_the_prompt() -> None:
    api = _Anchor()

    _provider(api).submit(BrowseRequest(task=TASK))

    assert api.bodies == [{"prompt": TASK, "async": True}]


@pytest.mark.usefixtures("key")
def test_provider_options_reach_anchor_but_cannot_make_the_task_block() -> None:
    """A blocking task answers with no workflow id, which would leave nothing to poll or cancel."""
    api = _Anchor()

    _provider(api).submit(
        BrowseRequest(task=TASK, provider_options={"agent": "openai-cua", "model": "gpt-5", "async": False})
    )

    assert api.bodies == [{"prompt": TASK, "agent": "openai-cua", "model": "gpt-5", "async": True}]


@pytest.mark.usefixtures("key")
def test_a_domain_list_is_refused_before_anything_is_billed() -> None:
    api = _Anchor()

    with pytest.raises(UnsupportedParameterError):
        _provider(api).submit(BrowseRequest(task=TASK, allowed_domains=["example.com"]))
    assert api.calls == []


# -- Answers -------------------------------------------------------------------


@pytest.mark.usefixtures("key")
def test_a_task_is_polled_until_it_answers_and_its_session_is_then_ended() -> None:
    api = _Anchor(polled=[RUNNING, RUNNING, ANSWERED])

    response = _provider(api).browse(BrowseRequest(task=TASK, start_url=START))

    assert api.calls == [START_CALL, POLL_CALL, POLL_CALL, POLL_CALL, END_SESSION]
    assert response.provider == "anchor"
    assert response.task == TASK
    assert response.answer == "Example Domain"
    assert response.structured is None
    assert response.request_id == WORKFLOW
    assert response.steps == [], "Anchor reports a step count, not the steps"
    assert response.raw == [ANSWERED["data"]]


@pytest.mark.usefixtures("key")
@pytest.mark.parametrize("end_status", [404, 503])
def test_a_session_that_cannot_be_ended_does_not_lose_the_answer(end_status: int) -> None:
    api = _Anchor(polled=[ANSWERED], end_status=end_status)

    response = _provider(api).browse(BrowseRequest(task=TASK))

    assert api.calls[-1] == END_SESSION
    assert response.answer == "Example Domain"


@pytest.mark.usefixtures("key")
async def test_a_session_that_cannot_be_ended_does_not_lose_the_answer_on_the_async_path() -> None:
    api = _Anchor(polled=[ANSWERED], end_status=503)

    response = await _provider(api).abrowse(BrowseRequest(task=TASK))

    assert api.calls[-1] == END_SESSION
    assert response.answer == "Example Domain"


@pytest.mark.usefixtures("key")
def test_a_running_task_keeps_its_session() -> None:
    api = _Anchor(polled=[RUNNING])

    progress = _provider(api).poll(BrowseRequest(task=TASK), WORKFLOW)

    assert progress.state == "running"
    assert progress.response is None
    assert api.calls == [POLL_CALL]


@pytest.mark.usefixtures("key")
def test_a_schema_answer_is_structured() -> None:
    api = _Anchor(polled=[SCHEMA_ANSWERED])

    response = _provider(api).browse(BrowseRequest(task=TASK, output_schema=SCHEMA))

    assert response.structured == {"heading": "Example Domain"}
    assert response.answer is None


@pytest.mark.usefixtures("key")
def test_a_schema_answer_that_is_not_json_stays_prose() -> None:
    api = _Anchor(polled=[ANSWERED])

    response = _provider(api).browse(BrowseRequest(task=TASK, output_schema=SCHEMA))

    assert response.structured is None
    assert response.answer == "Example Domain"


@pytest.mark.usefixtures("key")
async def test_the_async_path_starts_polls_answers_and_ends_the_session() -> None:
    api = _Anchor(polled=[RUNNING, ANSWERED])

    response = await _provider(api).abrowse(BrowseRequest(task=TASK))

    assert api.calls == [START_CALL, POLL_CALL, POLL_CALL, END_SESSION]
    assert response.answer == "Example Domain"


# -- Failures ------------------------------------------------------------------


@pytest.mark.usefixtures("key")
def test_a_completed_workflow_whose_agent_failed_is_a_failure_with_anchors_reason() -> None:
    api = _Anchor(polled=[BAD_MODEL])
    provider = _provider(api)

    progress = provider.poll(BrowseRequest(task=TASK), WORKFLOW)
    assert progress.state == "failed"
    assert progress.detail == "Model 'no-such-model' is not available."
    assert progress.response is None
    assert api.calls == [POLL_CALL, END_SESSION], "a failed task's session is ended too"

    with pytest.raises(ProviderError, match="not available"):
        provider.browse(BrowseRequest(task=TASK))


@pytest.mark.usefixtures("key")
def test_a_failed_workflow_fails_with_its_error() -> None:
    api = _Anchor(polled=[WORKFLOW_FAILED])

    progress = _provider(api).poll(BrowseRequest(task=TASK), WORKFLOW)

    assert progress.state == "failed"
    assert progress.detail == "Workflow crashed"


@pytest.mark.usefixtures("key")
def test_a_status_anchor_has_never_reported_is_not_passed_through() -> None:
    """Treating an unknown state as "still running" would poll a finished task until the timeout."""
    api = _Anchor(polled=[_status("PAUSED")])

    with pytest.raises(ProviderError, match="unrecognized"):
        _provider(api).poll(BrowseRequest(task=TASK), WORKFLOW)


# -- Cancelling ----------------------------------------------------------------


@pytest.mark.usefixtures("key")
def test_cancelling_ends_the_tasks_session_and_the_task_then_reads_as_cancelled() -> None:
    api = _Anchor(polled=[RUNNING, SESSION_ENDED])
    provider = _provider(api)
    job = provider.submit(BrowseRequest(task=TASK))

    assert job.cancel() is True
    assert api.calls == [START_CALL, POLL_CALL, END_SESSION]

    progress = provider.poll(BrowseRequest(task=TASK), WORKFLOW)
    assert progress.state == "cancelled"
    assert progress.detail == "Session termination requested through API"


@pytest.mark.usefixtures("key")
async def test_cancelling_works_on_the_async_path_too() -> None:
    api = _Anchor(polled=[RUNNING])

    assert await _provider(api).acancel(WORKFLOW) is True
    assert api.calls == [POLL_CALL, END_SESSION]


@pytest.mark.usefixtures("key")
def test_a_task_with_no_session_yet_cannot_be_cancelled() -> None:
    api = _Anchor(polled=[_status("RUNNING", sessionId=None)])

    assert _provider(api).cancel(WORKFLOW) is False
    assert api.calls == [POLL_CALL]


@pytest.mark.usefixtures("key")
def test_a_task_that_already_finished_is_not_cancelled() -> None:
    api = _Anchor(polled=[ANSWERED])

    assert _provider(api).cancel(WORKFLOW) is False
    assert api.calls == [POLL_CALL]


@pytest.mark.usefixtures("key")
def test_a_workflow_id_cannot_point_a_request_elsewhere() -> None:
    api = _Anchor(polled=[RUNNING])

    _provider(api).poll(BrowseRequest(task=TASK), "1/../../v1/sessions")

    assert api.calls == [("GET", "/v1/tools/perform-web-task/1%2F..%2F..%2Fv1%2Fsessions/status")]


# -- Live ----------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set")
def test_live_browse_answers_a_simple_task() -> None:
    from tests.conftest import billing_aware
    from web_router import WebRouter

    with WebRouter() as router, billing_aware("anchor"):
        response = router.browse(
            "What is the main heading (h1) of this page? Answer with the heading text only.",
            provider="anchor",
            start_url="https://example.com",
            timeout=300,
        )

    assert response.provider == "anchor"
    assert response.answer
    assert "example" in response.answer.lower()
    assert response.request_id
    _assert_session_ended(response.raw)


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set")
def test_live_browse_answers_in_the_schema_within_the_step_limit() -> None:
    from tests.conftest import billing_aware
    from web_router import WebRouter

    max_steps = 5
    with WebRouter() as router, billing_aware("anchor"):
        response = router.browse(
            "Report the page's main heading (h1).",
            provider="anchor",
            start_url="https://example.com",
            output_schema=SCHEMA,
            max_steps=max_steps,
            timeout=300,
        )

    assert isinstance(response.structured, dict)
    assert "example" in str(response.structured.get("heading", "")).lower()
    assert response.raw is not None
    assert 0 < response.raw[0]["result"]["steps"] <= max_steps
    _assert_session_ended(response.raw)


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set")
def test_live_cancel_stops_the_task() -> None:
    from tests.conftest import billing_aware
    from web_router import WebRouter

    with WebRouter() as router, billing_aware("anchor"):
        job = router.submit_browse(
            "Open each of the first 10 links on this page one by one and summarize each.",
            provider="anchor",
            start_url="https://news.ycombinator.com",
            max_steps=30,
        )
        progress = job.status()
        for _ in range(20):
            if job.cancel():
                break
            progress = job.status()
            assert not progress.is_terminal, "the task finished before it could be cancelled"
        else:
            pytest.fail("Anchor never reported the task's session")
        for _ in range(30):
            progress = job.status()
            if progress.is_terminal:
                break

    assert progress.state == "cancelled"


def _assert_session_ended(raw: list[dict[str, Any]] | None) -> None:
    """The session Anchor opened for the task is no longer running once the task's answer is in."""
    assert raw is not None
    session_id = raw[0]["sessionId"]
    response = httpx.get(
        f"https://api.anchorbrowser.io/v1/sessions/{session_id}",
        headers={"anchor-api-key": os.environ["ANCHOR_API_KEY"]},
        timeout=30,
    )
    response.raise_for_status()
    assert response.json()["data"]["status"] != "running"
