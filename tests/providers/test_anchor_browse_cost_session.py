"""Whose charge an answer carries: that of a session Anchor opened for the task, read from that session's own record.

A session is charged for all that ran in it, so its charge is a task's cost only when the task had the session
to itself. The provider knows that of the tasks it started, from the request that started them. Of any other
task it does not, so that task's answer states no cost: one started elsewhere and picked up by its id, or one
sent into a session of the caller's.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx
import pytest

from tests.providers._anchor_browse import (  # noqa: F401  (fixtures)
    ANSWERED,
    BAD_MODEL,
    END_SESSION,
    ENDED_SESSION,
    POLL_CALL,
    READ_SESSION,
    RUNNING,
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
from web_router.exceptions import ProviderError
from web_router.providers.anchor_browse import AnchorBrowseProvider
from web_router.types import BrowseRequest

pytestmark = pytest.mark.usefixtures("no_waiting", "key")

CHARGED = 0.11021
NO_COST = ("Example Domain", None, None)
"""The task's answer, its cost and the cost's source, when the answer states no cost."""

OTHER_SESSION = "00000000-0000-4000-8000-0000000000ff"


# -- A task this provider did not start in a session Anchor opened for it -------


def test_a_task_started_elsewhere_and_picked_up_by_its_id_reports_no_cost(caplog: pytest.LogCaptureFixture) -> None:
    """The id does not say how the task was started: the process that did may have sent it into a session of its
    own. The session is still ended, as any finished task's is, and not read."""
    api = Anchor()

    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        response = provider_on(api).reattach(BrowseRequest(task=TASK), WORKFLOW).result()

    assert api.calls == [POLL_CALL, END_SESSION]
    assert (response.answer, response.cost_usd, response.cost_source) == NO_COST
    assert "this provider holds no record of starting the task in a session Anchor opened for it" in caplog.text


async def test_a_task_started_elsewhere_reports_no_cost_on_the_async_path() -> None:
    api = Anchor()

    job = await provider_on(api).areattach(BrowseRequest(task=TASK), WORKFLOW)
    response = await job.aresult()

    assert api.calls == [POLL_CALL, END_SESSION]
    assert (response.answer, response.cost_usd, response.cost_source) == NO_COST


def test_a_task_picked_up_again_by_the_provider_that_started_it_reports_its_cost() -> None:
    """Coming back to a task does not lose what its start knew, as long as the same provider is asked."""
    api = Anchor(polled=[RUNNING, ANSWERED])
    provider = provider_on(api)
    started = provider.submit(BrowseRequest(task=TASK))

    response = provider.reattach(BrowseRequest(task=TASK), started.job_id).result()

    assert api.calls == [START_CALL, POLL_CALL, POLL_CALL, END_SESSION, READ_SESSION]
    assert (response.cost_usd, response.cost_source) == (pytest.approx(CHARGED), "reported")


SESSION_OF_THE_CALLERS: dict[str, Any] = {
    "a-mapping": {"sessionId": SESSION},
    "a-query-string": f"sessionId={SESSION}",
    "pairs": [("sessionId", SESSION)],
}
"""The forms httpx takes a client's ``params`` in, each naming a session for every task to run in."""


@pytest.mark.parametrize("params", SESSION_OF_THE_CALLERS.values(), ids=SESSION_OF_THE_CALLERS.keys())
def test_a_task_sent_into_a_session_of_the_callers_reports_no_cost(params: Any) -> None:
    """Such a session is charged for whatever else ran in it, so its charge is not what this task cost.

    Anchor's pricing page says to give a task a session of its own to measure it. A budget then keeps its own
    figure for the call.
    """
    api = Anchor()
    provider = AnchorBrowseProvider(transport=httpx.MockTransport(api), params=params)

    response = provider.browse(BrowseRequest(task=TASK))

    assert [method for method, _ in api.calls] == ["POST", "GET", "DELETE"], "started, polled and ended: not read"
    assert all(f"sessionId={SESSION}" in path for _, path in api.calls)
    assert (response.answer, response.cost_usd, response.cost_source) == NO_COST


async def test_a_task_sent_into_a_session_of_the_callers_reports_no_cost_on_the_async_path() -> None:
    api = Anchor()
    provider = AnchorBrowseProvider(transport=httpx.MockTransport(api), params={"sessionId": SESSION})

    response = await provider.abrowse(BrowseRequest(task=TASK))

    assert [method for method, _ in api.calls] == ["POST", "GET", "DELETE"]
    assert (response.answer, response.cost_usd, response.cost_source) == NO_COST


def test_the_parameter_is_read_off_the_request_that_started_the_task_whatever_put_it_there() -> None:
    """A request hook, here: the provider looks at what went out, not at how its client was set up."""

    def into_a_session(request: httpx.Request) -> None:
        request.url = request.url.copy_merge_params({"sessionId": SESSION})

    api = Anchor()
    provider = AnchorBrowseProvider(transport=httpx.MockTransport(api), event_hooks={"request": [into_a_session]})

    response = provider.browse(BrowseRequest(task=TASK))

    assert [method for method, _ in api.calls] == ["POST", "GET", "DELETE"]
    assert (response.answer, response.cost_usd, response.cost_source) == NO_COST


# -- What a start knew is kept until the task is seen to be over ----------------


def test_a_task_seen_to_be_over_is_let_go_of_and_states_no_cost_when_asked_for_again() -> None:
    """A provider that lives on holds the tasks still going, not every task it ever ran."""
    api = Anchor()
    provider = provider_on(api)

    first = provider.browse(BrowseRequest(task=TASK))
    assert first.cost_source == "reported"
    assert provider._own_sessions == set()

    again = provider.reattach(BrowseRequest(task=TASK), WORKFLOW).result()

    assert api.calls[-2:] == [POLL_CALL, END_SESSION], "ended again, which Anchor allows, and not read"
    assert (again.answer, again.cost_usd, again.cost_source) == NO_COST


class _Unhurried(Anchor):
    """An Anchor that lets another poll in before each of its answers, as a network does."""

    async def __call__(self, request: httpx.Request) -> httpx.Response:  # type: ignore[override]
        loop = asyncio.get_running_loop()
        turn: asyncio.Future[None] = loop.create_future()
        loop.call_soon(turn.set_result, None)
        await turn  # not `asyncio.sleep(0)`, which the `no_waiting` fixture stills
        return super().__call__(request)


async def test_two_polls_that_overlap_as_the_task_ends_both_state_its_cost() -> None:
    """The start is let go of once a poll has read the cost, not before. Let go of first, the second poll would
    state no cost, and where it came back first a budget would settle the task at its estimate."""
    provider = provider_on(_Unhurried())
    job = await provider.asubmit(BrowseRequest(task=TASK))

    polls = [provider.apoll(BrowseRequest(task=TASK), job.job_id) for _ in range(2)]
    first, second = await asyncio.gather(*polls)

    assert [progress.response.cost_usd for progress in (first, second) if progress.response] == [CHARGED, CHARGED]
    assert provider._own_sessions == set()


def test_a_task_still_going_is_held() -> None:
    provider = provider_on(Anchor(polled=[RUNNING]))

    provider.submit(BrowseRequest(task=TASK)).status()

    assert provider._own_sessions == {WORKFLOW}


def test_a_failed_task_is_let_go_of() -> None:
    provider = provider_on(Anchor(polled=[BAD_MODEL]))

    with pytest.raises(ProviderError):
        provider.browse(BrowseRequest(task=TASK))

    assert provider._own_sessions == set()


def test_a_cancelled_task_is_let_go_of() -> None:
    """No answer will come of it, so there is no cost to read, whether or not it is asked about again."""
    provider = provider_on(Anchor(polled=[RUNNING]))
    job = provider.submit(BrowseRequest(task=TASK))

    assert job.cancel() is True
    assert provider._own_sessions == set()


# -- The record that is read ----------------------------------------------------


def test_the_record_of_another_session_states_no_cost(caplog: pytest.LogCaptureFixture) -> None:
    """A charge is the task's only on the record of the session the task ran in, whatever the read was answered
    with."""
    api = Anchor(session=ended_session(session_id=OTHER_SESSION))

    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        response = provider_on(api).browse(BrowseRequest(task=TASK))

    assert api.calls[-1] == READ_SESSION
    assert (response.answer, response.cost_usd, response.cost_source) == NO_COST
    assert "the reply names another session, or none" in caplog.text


def test_a_record_that_does_not_say_which_session_it_is_of_states_no_cost() -> None:
    record = {name: value for name, value in ENDED_SESSION["data"].items() if name != "session_id"}

    response = provider_on(Anchor(session={"data": record})).browse(BrowseRequest(task=TASK))

    assert (response.answer, response.cost_usd, response.cost_source) == NO_COST


def test_only_session_id_says_which_session_a_record_is_of() -> None:
    """A record has an ``id`` of its own, which is the session's only while the session runs: on the record of an
    ended one it is another. So an ``id`` that matches does not make a record the session's."""
    api = Anchor(session=ended_session(id=SESSION, session_id=OTHER_SESSION))

    response = provider_on(api).browse(BrowseRequest(task=TASK))

    assert (response.answer, response.cost_usd, response.cost_source) == NO_COST


# -- An id out of a reply, in a log ---------------------------------------------


@pytest.mark.parametrize(
    ("end_status", "logged"),
    [(200, "could not read what task session"), (503, "could not end task session")],
    ids=["the-read", "the-end"],
)
def test_a_session_id_with_a_line_break_reaches_the_debug_log_quoted(
    end_status: int, logged: str, caplog: pytest.LogCaptureFixture
) -> None:
    """The id comes out of Anchor's reply. Quoted, as it is in the request's path, it cannot start a log line
    of its own."""
    task = {**ANSWERED["data"], "sessionId": "abc\ndef"}
    api = Anchor(polled=[{**task, "data": task}], end_status=end_status)

    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        response = provider_on(api).browse(BrowseRequest(task=TASK))

    assert response.answer == "Example Domain"
    lines = [record.getMessage() for record in caplog.records if logged in record.getMessage()]
    assert lines and all("abc%0Adef" in line and "\n" not in line for line in lines)
