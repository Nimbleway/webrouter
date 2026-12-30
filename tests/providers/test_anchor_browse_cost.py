"""What an Anchor browse task cost: read from the task's session once it has ended, never from the task itself.

A task's answer states no cost. Each task runs in a session Anchor opens for it, and an ended session states
what it was charged: its creation, its seconds, its data and the task's AI steps. Seen live on 2026-12-30: the
session read ``"0.00000"`` while it ran, its figure in the read made at once after it was ended, and the same
figure 30 and 60 seconds later. The live check is in ``test_anchor_browse.py``.
"""

from __future__ import annotations

import logging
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
from web_router.providers.anchor_browse import AnchorBrowseProvider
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


def test_with_under_half_a_second_left_of_its_callers_wait_the_session_is_not_read() -> None:
    """The base class starts no call an answer can go without then: ``tests/test_deadline_optional.py``."""
    api = Anchor()

    response = provider_on(api).browse(BrowseRequest(task=TASK), timeout=0.4)

    assert api.calls == [START_CALL, POLL_CALL, END_SESSION], "the session is still ended"
    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)


async def test_with_under_half_a_second_left_the_session_is_not_read_on_the_async_path() -> None:
    api = Anchor()

    response = await provider_on(api).abrowse(BrowseRequest(task=TASK), timeout=0.4)

    assert api.calls == [START_CALL, POLL_CALL, END_SESSION]
    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)


@pytest.mark.parametrize(
    ("timeout", "most"), [(600.0, 5.0), (3.0, 3.0), (None, 5.0)], ids=["a-long-wait", "three-seconds-left", "none-set"]
)
def test_no_wait_of_the_request_that_reads_the_session_is_given_longer_than_the_read_is(
    timeout: float | None, most: float
) -> None:
    """Five seconds, or what is left of the caller's wait when that is less: the base class's wait, not Anchor's.

    The caller stops waiting for the read then, whatever the request does: ``test_anchor_browse_cost_stalled.py``.
    This is what ends a sync request nobody waits for any longer, where one of this client may wait two minutes.
    """
    api = Anchor()

    provider_on(api).browse(BrowseRequest(task=TASK), timeout=timeout)

    given = dict(zip(api.calls, api.waits, strict=True))
    assert most - 0.5 <= given[READ_SESSION] <= most, "half a second of room for a slow machine, none the other way"


SESSION_OF_THE_CALLERS: dict[str, Any] = {
    "a-mapping": {"sessionId": SESSION},
    "a-query-string": f"sessionId={SESSION}",
    "pairs": [("sessionId", SESSION)],
}
"""The forms httpx takes a client's ``params`` in, each naming a session for every task to run in."""


@pytest.mark.parametrize("params", SESSION_OF_THE_CALLERS.values(), ids=SESSION_OF_THE_CALLERS.keys())
def test_a_task_run_in_a_session_of_the_callers_reports_no_cost(params: Any, caplog: pytest.LogCaptureFixture) -> None:
    """Such a session is charged for whatever else ran in it, so its charge is not what this task cost.

    Anchor's pricing page says to give a task a session of its own to measure it. A budget then keeps its own
    figure for the call. The session is still ended, as any task's is, and not read.
    """
    api = Anchor()
    provider = AnchorBrowseProvider(transport=httpx.MockTransport(api), params=params)

    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        response = provider.browse(BrowseRequest(task=TASK))

    assert [method for method, _ in api.calls] == ["POST", "GET", "DELETE"], "started, polled and ended: not read"
    assert all(f"sessionId={SESSION}" in path for _, path in api.calls)
    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)
    assert "the task ran in a session named by sessionId" in caplog.text


async def test_a_task_run_in_a_session_of_the_callers_reports_no_cost_on_the_async_path() -> None:
    api = Anchor()
    provider = AnchorBrowseProvider(transport=httpx.MockTransport(api), params={"sessionId": SESSION})

    response = await provider.abrowse(BrowseRequest(task=TASK))

    assert [method for method, _ in api.calls] == ["POST", "GET", "DELETE"]
    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)


def test_a_wait_with_time_left_reads_the_cost() -> None:
    api = Anchor()

    response = provider_on(api).browse(BrowseRequest(task=TASK), timeout=60)

    assert api.calls[-1] == READ_SESSION
    assert (response.cost_usd, response.cost_source) == (pytest.approx(CHARGED), "reported")


NOT_A_COST: dict[str, Any] = {
    "still-running": "0.00000",
    "zero": 0,
    "null": None,
    "words": "n/a",
    "empty": "",
    "negative": "-0.01",
    "nan": "nan",
    "infinite": "inf",
    "a-flag": True,
    "a-list": ["0.11021"],
    "digit-separators": "1_000",
    "an-exponent": "1e3",
    "a-sign": "+0.5",
    "a-space": " 0.5",
    "no-whole-part": ".5",
    "another-scripts-digits": "\u0660.\u0665",
    "too-large-for-a-number": "9" * 400,
}
"""What ``credits_used`` may hold that is no figure Anchor stated for an ended session, by what is wrong with it."""


@pytest.mark.parametrize("credits_used", NOT_A_COST.values(), ids=NOT_A_COST.keys())
def test_a_figure_that_is_not_what_a_task_cost_states_nothing(
    credits_used: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """Zero is what a session reads while it runs; an ended one was charged for its creation at least.

    And only plain decimal text is a figure: ``float()`` reads ``"1_000"`` as a thousand dollars, which a budget
    would then settle at.
    """
    api = Anchor(session=ended_session(credits_used=credits_used))

    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        response = provider_on(api).browse(BrowseRequest(task=TASK))

    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)
    assert "the reply's credits_used is not a figure above zero" in caplog.text


NO_FIGURE: dict[str, dict[str, Any]] = {
    "a-session-without-one": {"data": {k: v for k, v in ENDED_SESSION["data"].items() if k != "credits_used"}},
    "an-empty-object": {},
    "an-error-sent-with-a-success-status": {"error": {"code": 404, "message": "Session not found"}},
}
"""Objects a read may be answered with that hold no ``credits_used``."""


@pytest.mark.parametrize("reply", NO_FIGURE.values(), ids=NO_FIGURE.keys())
def test_an_object_with_no_figure_states_nothing_and_the_log_says_which(
    reply: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    """Such a reply is no session that ended, and reads apart from a session whose figure is not a cost."""
    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        response = provider_on(Anchor(session=reply)).browse(BrowseRequest(task=TASK))

    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)
    assert "the reply has no credits_used" in caplog.text
    assert KEY not in caplog.text and "Session not found" not in caplog.text, "the reply is never quoted"


@pytest.mark.parametrize(("credits_used", "cost"), [("2", 2.0), ("12.50", 12.5)], ids=["whole", "with-a-fraction"])
def test_plain_decimal_text_is_a_figure_whole_or_with_a_fraction(credits_used: str, cost: float) -> None:
    api = Anchor(session=ended_session(credits_used=credits_used))

    response = provider_on(api).browse(BrowseRequest(task=TASK))

    assert (response.cost_usd, response.cost_source) == (cost, "reported")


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
