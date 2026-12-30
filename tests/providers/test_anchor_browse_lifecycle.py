"""Anchor browse provider tests: polling, Anchor's states, the session a task leaves running, and cancelling.

The recorded payloads, in ``_anchor_browse.py``, are the shapes live tasks
returned on 2026-12-10. Those same tasks showed the three things this provider
is built around:

- ``COMPLETED`` only means the workflow ran. A failed agent, an unknown model
  and a session ended mid-run all came back ``COMPLETED``, with ``result.status``
  set to ``error``.
- The session Anchor opens for a task was still ``running`` 15 seconds after
  the task completed, so the provider ends it.
- There is no endpoint to stop a task, and ending its session stopped one
  within seconds, so that is how a task is cancelled.

The live checks are in ``test_anchor_browse.py``.
"""

from __future__ import annotations

import logging

import httpx
import pytest

from tests.providers._anchor_browse import (  # noqa: F401  (fixtures)
    ANSWERED,
    BAD_MODEL,
    END_SESSION,
    POLL_CALL,
    READ_SESSION,
    RUNNING,
    SCHEMA,
    SCHEMA_ANSWERED,
    SESSION_ENDED,
    START,
    START_CALL,
    TASK,
    WORKFLOW,
    WORKFLOW_FAILED,
    Anchor,
    key,
    no_waiting,
    provider_on,
    task_status,
)
from web_router.exceptions import ProviderError
from web_router.types import BrowseRequest

pytestmark = pytest.mark.usefixtures("no_waiting")

DROPPED = httpx.ConnectError("connection dropped")


# -- Answers -------------------------------------------------------------------


@pytest.mark.usefixtures("key")
def test_a_task_is_polled_until_it_answers_and_its_session_is_then_ended() -> None:
    api = Anchor(polled=[RUNNING, RUNNING, ANSWERED])

    response = provider_on(api).browse(BrowseRequest(task=TASK, start_url=START))

    assert api.calls == [START_CALL, POLL_CALL, POLL_CALL, POLL_CALL, END_SESSION, READ_SESSION]
    assert response.provider == "anchor"
    assert response.task == TASK
    assert response.answer == "Example Domain"
    assert response.structured is None
    assert response.request_id == WORKFLOW
    assert response.steps == [], "Anchor reports a step count, not the steps"
    assert response.raw == [ANSWERED["data"]]


@pytest.mark.usefixtures("key")
@pytest.mark.parametrize(
    "end_status", [404, 503, httpx.ConnectError("connection dropped")], ids=["404", "503", "dropped"]
)
def test_a_session_that_cannot_be_ended_does_not_lose_the_answer(
    end_status: int | Exception, caplog: pytest.LogCaptureFixture
) -> None:
    api = Anchor(polled=[ANSWERED], end_status=end_status)

    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        response = provider_on(api).browse(BrowseRequest(task=TASK))

    assert api.calls[-1] == END_SESSION
    assert response.answer == "Example Domain"
    assert "could not end task session" in caplog.text


@pytest.mark.usefixtures("key")
@pytest.mark.parametrize("end_status", [503, DROPPED], ids=["503", "dropped"])
async def test_a_session_that_cannot_be_ended_does_not_lose_the_answer_on_the_async_path(
    end_status: int | Exception,
) -> None:
    api = Anchor(polled=[ANSWERED], end_status=end_status)

    response = await provider_on(api).abrowse(BrowseRequest(task=TASK))

    assert api.calls[-1] == END_SESSION
    assert response.answer == "Example Domain"


@pytest.mark.usefixtures("key")
def test_a_running_task_keeps_its_session() -> None:
    api = Anchor(polled=[RUNNING])

    progress = provider_on(api).poll(BrowseRequest(task=TASK), WORKFLOW)

    assert progress.state == "running"
    assert progress.response is None
    assert api.calls == [POLL_CALL]


@pytest.mark.usefixtures("key")
def test_a_schema_answer_is_structured() -> None:
    api = Anchor(polled=[SCHEMA_ANSWERED])

    response = provider_on(api).browse(BrowseRequest(task=TASK, output_schema=SCHEMA))

    assert response.structured == {"heading": "Example Domain"}
    assert response.answer is None


@pytest.mark.usefixtures("key")
def test_a_schema_answer_that_is_not_json_stays_prose() -> None:
    api = Anchor(polled=[ANSWERED])

    response = provider_on(api).browse(BrowseRequest(task=TASK, output_schema=SCHEMA))

    assert response.structured is None
    assert response.answer == "Example Domain"


@pytest.mark.usefixtures("key")
async def test_the_async_path_starts_polls_answers_and_ends_the_session() -> None:
    api = Anchor(polled=[RUNNING, ANSWERED])

    response = await provider_on(api).abrowse(BrowseRequest(task=TASK))

    assert api.calls == [START_CALL, POLL_CALL, POLL_CALL, END_SESSION, READ_SESSION]
    assert response.answer == "Example Domain"


# -- Failures ------------------------------------------------------------------


@pytest.mark.usefixtures("key")
def test_a_completed_workflow_whose_agent_failed_is_a_failure_with_anchors_reason() -> None:
    api = Anchor(polled=[BAD_MODEL])
    provider = provider_on(api)

    progress = provider.poll(BrowseRequest(task=TASK), WORKFLOW)
    assert progress.state == "failed"
    assert progress.detail == "Model 'no-such-model' is not available."
    assert progress.response is None
    assert api.calls == [POLL_CALL, END_SESSION], "a failed task's session is ended too"

    with pytest.raises(ProviderError, match="not available"):
        provider.browse(BrowseRequest(task=TASK))


@pytest.mark.usefixtures("key")
def test_a_failed_workflow_fails_with_its_error() -> None:
    api = Anchor(polled=[WORKFLOW_FAILED])

    progress = provider_on(api).poll(BrowseRequest(task=TASK), WORKFLOW)

    assert progress.state == "failed"
    assert progress.detail == "Workflow crashed"


@pytest.mark.usefixtures("key")
def test_a_status_anchor_has_never_reported_is_not_passed_through() -> None:
    """Treating an unknown state as "still running" would poll a finished task until the timeout."""
    api = Anchor(polled=[task_status("PAUSED")])

    with pytest.raises(ProviderError, match="unrecognized"):
        provider_on(api).poll(BrowseRequest(task=TASK), WORKFLOW)


# -- Cancelling ----------------------------------------------------------------


@pytest.mark.usefixtures("key")
def test_cancelling_ends_the_tasks_session_and_the_task_then_reads_as_cancelled() -> None:
    api = Anchor(polled=[RUNNING, SESSION_ENDED])
    provider = provider_on(api)
    job = provider.submit(BrowseRequest(task=TASK))

    assert job.cancel() is True
    assert api.calls == [START_CALL, POLL_CALL, END_SESSION]

    progress = provider.poll(BrowseRequest(task=TASK), WORKFLOW)
    assert progress.state == "cancelled"
    assert progress.detail == "Session termination requested through API"


@pytest.mark.usefixtures("key")
async def test_cancelling_works_on_the_async_path_too() -> None:
    api = Anchor(polled=[RUNNING])

    assert await provider_on(api).acancel(WORKFLOW) is True
    assert api.calls == [POLL_CALL, END_SESSION]


@pytest.mark.usefixtures("key")
def test_a_task_with_no_session_yet_cannot_be_cancelled() -> None:
    api = Anchor(polled=[task_status("RUNNING", sessionId=None)])

    assert provider_on(api).cancel(WORKFLOW) is False
    assert api.calls == [POLL_CALL]


@pytest.mark.usefixtures("key")
def test_a_task_that_already_finished_is_not_cancelled() -> None:
    api = Anchor(polled=[ANSWERED])

    assert provider_on(api).cancel(WORKFLOW) is False
    assert api.calls == [POLL_CALL]


@pytest.mark.usefixtures("key")
def test_a_workflow_id_cannot_point_a_request_elsewhere() -> None:
    api = Anchor(polled=[RUNNING])

    provider_on(api).poll(BrowseRequest(task=TASK), "1/../../v1/sessions")

    assert api.calls == [("GET", "/v1/tools/perform-web-task/1%2F..%2F..%2Fv1%2Fsessions/status")]
