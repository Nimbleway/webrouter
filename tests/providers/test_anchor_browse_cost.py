"""What an Anchor browse task cost: read from the task's session once it has ended, never from the task itself.

A task's answer states no cost. Each task runs in a session Anchor opens for it, and an ended session states
what it was charged: its creation, its seconds, its data and the task's AI steps. Seen live on 2026-12-30: the
session read ``"0.00000"`` while it ran, its figure in the read made at once after it was ended, and the same
figure 30 and 60 seconds later. The live check is in ``test_anchor_browse.py``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from tests.providers._anchor_browse import (  # noqa: F401  (fixtures)
    ANSWERED,
    BAD_MODEL,
    END_SESSION,
    ENDED_SESSION,
    KEY,
    POLL_CALL,
    READ_SESSION,
    SESSION,
    START_CALL,
    TASK,
    WORKFLOW,
    Anchor,
    ended_session,
    key,
    no_waiting,
    provider_on,
)
from web_router import Budget, SharedBudget, SpendEntry, WebRouter
from web_router.mcp.redaction import redact
from web_router.mcp.shaping import shape_browse
from web_router.types import BrowseRequest

pytestmark = pytest.mark.usefixtures("no_waiting", "key")

CHARGED = 0.11021
"""What :data:`ENDED_SESSION` says its task cost, in US dollars."""


def test_an_answer_carries_what_anchor_charged_the_tasks_session() -> None:
    api = Anchor()

    response = provider_on(api).browse(BrowseRequest(task=TASK))

    assert api.calls == [START_CALL, POLL_CALL, END_SESSION, READ_SESSION], "read once the session has ended"
    assert (response.cost_usd, response.cost_source) == (pytest.approx(CHARGED), "reported")


async def test_the_async_path_reports_the_same_cost() -> None:
    api = Anchor()

    response = await provider_on(api).abrowse(BrowseRequest(task=TASK))

    assert api.calls == [START_CALL, POLL_CALL, END_SESSION, READ_SESSION]
    assert (response.cost_usd, response.cost_source) == (pytest.approx(CHARGED), "reported")


def test_the_reported_cost_reaches_the_routers_answer_its_spend_log_and_the_mcp_result() -> None:
    """The router estimates a cost only where the answer states none, so the three read Anchor's figure."""
    entries: list[SpendEntry] = []
    with WebRouter() as router:
        router.log_spend(SimpleNamespace(record=entries.append))
        response = router.browse(TASK, provider=provider_on(Anchor()))

    assert (response.cost_usd, response.cost_source) == (pytest.approx(CHARGED), "reported")
    assert response.elapsed_s is not None
    assert [(entry.method, entry.provider, entry.cost_usd, entry.cost_source) for entry in entries] == [
        ("browse", "anchor", pytest.approx(CHARGED), "reported")
    ]
    shown = shape_browse(response, "handle", budget=4000)
    assert (shown["cost_usd"], shown["cost_source"]) == (pytest.approx(CHARGED, abs=1e-4), "reported")


def test_a_budget_settles_the_task_at_what_anchor_charged_not_at_its_flat_estimate() -> None:
    """Anchor's list price is a floor, so a cost cap runs the task only at a flat ``unpriced`` estimate."""
    with SharedBudget(Budget(max_cost_usd=1.0, unpriced=0.5)) as shared, WebRouter() as router:
        router.browse(TASK, provider=provider_on(Anchor()))

    assert shared.status().spent_usd == pytest.approx(CHARGED)


@pytest.mark.parametrize("end_status", [503, httpx.ConnectError("connection dropped")], ids=["503", "dropped"])
def test_a_session_that_could_not_be_ended_is_not_read_for_a_cost(end_status: int | Exception) -> None:
    """A session still running reads zero, so there is nothing to learn from it."""
    api = Anchor(end_status=end_status)

    response = provider_on(api).browse(BrowseRequest(task=TASK))

    assert api.calls == [START_CALL, POLL_CALL, END_SESSION]
    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)
    assert response.raw == [ANSWERED["data"]]


@pytest.mark.parametrize("session", [404, 503, httpx.ConnectError("connection dropped")], ids=["404", "503", "dropped"])
def test_a_session_that_cannot_be_read_does_not_lose_the_answer(
    session: int | Exception, caplog: pytest.LogCaptureFixture
) -> None:
    api = Anchor(session=session)

    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        response = provider_on(api).browse(BrowseRequest(task=TASK))

    assert api.calls[-1] == READ_SESSION
    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)
    assert response.raw == [ANSWERED["data"]]
    assert "could not read what task session" in caplog.text


@pytest.mark.parametrize("session", [503, httpx.ConnectError("connection dropped")], ids=["503", "dropped"])
async def test_a_session_that_cannot_be_read_does_not_lose_the_answer_on_the_async_path(
    session: int | Exception,
) -> None:
    api = Anchor(session=session)

    response = await provider_on(api).abrowse(BrowseRequest(task=TASK))

    assert api.calls[-1] == READ_SESSION
    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)


def test_a_failed_read_is_logged_without_the_reply_it_got(caplog: pytest.LogCaptureFixture) -> None:
    """An HTTP error's message quotes the reply, and a reply about a session can name the account's key."""
    api = Anchor(session=(500, ENDED_SESSION))

    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        response = provider_on(api).browse(BrowseRequest(task=TASK))

    assert (response.answer, response.cost_usd) == ("Example Domain", None)
    assert "could not read what task session" in caplog.text
    assert "(ProviderError, HTTP 500)" in caplog.text
    assert KEY not in caplog.text and "credits_used" not in caplog.text


@pytest.mark.parametrize(
    ("end_status", "reason"),
    [(503, "(ProviderError, HTTP 503)"), (httpx.ConnectError("connection dropped"), "(ConnectError)")],
    ids=["503", "dropped"],
)
def test_a_failed_end_is_logged_by_its_type_and_status_alone(
    end_status: int | Exception, reason: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        provider_on(Anchor(end_status=end_status)).browse(BrowseRequest(task=TASK))

    assert "could not end task session" in caplog.text and reason in caplog.text
    assert "connection dropped" not in caplog.text and "success" not in caplog.text, "never the error's message"


NOT_A_SESSION = pytest.mark.parametrize(
    "body",
    [b"", b"<html>502</html>", b"[]", b'"completed"', b"3", b"null"],
    ids=["empty", "html", "list", "text", "number", "null"],
)
"""A reply with a success status that is no session: a body that is not JSON, and JSON that is not an object."""


@NOT_A_SESSION
def test_a_reply_that_is_no_session_does_not_lose_the_answer(body: bytes, caplog: pytest.LogCaptureFixture) -> None:
    api = Anchor(session=body)

    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        response = provider_on(api).browse(BrowseRequest(task=TASK))

    assert api.calls[-1] == READ_SESSION
    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)
    assert "could not read what task session" in caplog.text


@NOT_A_SESSION
async def test_a_reply_that_is_no_session_does_not_lose_the_answer_on_the_async_path(body: bytes) -> None:
    response = await provider_on(Anchor(session=body)).abrowse(BrowseRequest(task=TASK))

    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)


def test_an_answer_is_not_held_past_its_callers_wait_to_read_what_it_cost() -> None:
    """A call inside a job may take half a second even when less is left, so the read is skipped by then."""
    api = Anchor()

    response = provider_on(api).browse(BrowseRequest(task=TASK), timeout=0.4)

    assert api.calls == [START_CALL, POLL_CALL, END_SESSION], "the session is still ended"
    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)


async def test_an_answer_is_not_held_past_its_callers_wait_on_the_async_path() -> None:
    api = Anchor()

    response = await provider_on(api).abrowse(BrowseRequest(task=TASK), timeout=0.4)

    assert api.calls == [START_CALL, POLL_CALL, END_SESSION]
    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)


class _StalledRead(Anchor):
    """An Anchor whose answer to the session read never finishes arriving."""

    async def __call__(self, request: httpx.Request) -> httpx.Response:  # type: ignore[override]
        if (request.method, request.url.raw_path.decode()) == READ_SESSION:
            self.calls.append(READ_SESSION)
            await asyncio.Event().wait()
        return super().__call__(request)


async def test_an_async_read_that_outlasts_its_callers_wait_is_cut_off_there(caplog: pytest.LogCaptureFixture) -> None:
    """A request's timeout bounds each read of the socket, not the whole reply, so the wait itself ends the read."""
    api = _StalledRead()
    started = time.monotonic()

    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        response = await provider_on(api).abrowse(BrowseRequest(task=TASK), timeout=0.7)

    assert time.monotonic() - started < 2, "not held for the read"
    assert api.calls == [START_CALL, POLL_CALL, END_SESSION, READ_SESSION]
    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)
    assert "(TimeoutError)" in caplog.text


def test_a_wait_with_time_left_reads_the_cost() -> None:
    api = Anchor()

    response = provider_on(api).browse(BrowseRequest(task=TASK), timeout=60)

    assert api.calls[-1] == READ_SESSION
    assert (response.cost_usd, response.cost_source) == (pytest.approx(CHARGED), "reported")


@pytest.mark.parametrize(
    "credits_used",
    ["0.00000", 0, None, "n/a", "", "-0.01", "nan", "inf", True, ["0.11021"]],
    ids=["still-running", "zero", "null", "words", "empty", "negative", "nan", "infinite", "a-flag", "a-list"],
)
def test_a_figure_that_is_not_what_a_task_cost_states_nothing(credits_used: Any) -> None:
    """Zero is what a session reads while it runs; an ended one was charged for its creation at least."""
    api = Anchor(session=ended_session(credits_used=credits_used))

    response = provider_on(api).browse(BrowseRequest(task=TASK))

    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)


def test_a_session_with_no_figure_states_nothing() -> None:
    session = {"data": {name: value for name, value in ENDED_SESSION["data"].items() if name != "credits_used"}}

    response = provider_on(Anchor(session=session)).browse(BrowseRequest(task=TASK))

    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)


def test_a_number_is_read_as_a_string_is() -> None:
    """Anchor's reference shows ``credits_used`` as a number; live sessions state a decimal string."""
    api = Anchor(session=ended_session(credits_used=0.01043))

    response = provider_on(api).browse(BrowseRequest(task=TASK))

    assert (response.cost_usd, response.cost_source) == (pytest.approx(0.01043), "reported")


def test_a_failed_tasks_session_is_ended_and_not_read() -> None:
    """A failed task has no answer to carry a cost, so the read would be a call for nothing."""
    api = Anchor(polled=[BAD_MODEL])

    progress = provider_on(api).poll(BrowseRequest(task=TASK), WORKFLOW)

    assert (progress.state, progress.response) == ("failed", None)
    assert api.calls == [POLL_CALL, END_SESSION]


def test_the_session_read_for_the_cost_is_not_kept_in_raw() -> None:
    """The session names the account's key, and its own id under a plain ``id`` that the MCP server's redaction
    lets through, so ``raw`` stays the task alone: nothing that shows ``raw`` finds either."""
    assert ENDED_SESSION["data"]["api_key"] == KEY
    shown, _ = redact(ENDED_SESSION["data"])
    assert shown["id"] == SESSION, "a session id under a plain name is not one the redaction knows"

    response = provider_on(Anchor()).browse(BrowseRequest(task=TASK))

    assert response.raw == [ANSWERED["data"]]
    assert KEY not in str(response.raw)
