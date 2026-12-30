"""Anchor browse provider, over Perform Web Task, Anchor's hosted browser agent.

Talks to the REST endpoints directly rather than through the ``anchorbrowser``
SDK: web-router starts, polls and stops a task, which an SDK dependency would
not simplify. Install with the ``all`` extra. Reads ``ANCHOR_API_KEY`` unless a
key is passed explicitly. Browser sessions are in :mod:`web_router.providers.anchor`.

The task's mapping (``start_url``, ``output_schema``, ``max_steps``), its
states, and the session it leaves running were checked against live tasks on
2026-12-10; see ``tests/providers/test_anchor_browse.py``. What an ended
session says the task cost was checked on 2026-12-30.
"""

from __future__ import annotations

import logging
import re
from typing import Any, ClassVar
from urllib.parse import quote

import httpx

from web_router.constants import ENV_ANCHOR_API_KEY, PROVIDER_ANCHOR
from web_router.constants_anchor import (
    ANCHOR_API_KEY_HEADER,
    ANCHOR_ASYNC_BODY,
    ANCHOR_BASE_URL,
    ANCHOR_BROWSE_FIELDS,
    ANCHOR_CREDITS_FIELD,
    ANCHOR_CREDITS_PATTERN,
    ANCHOR_SESSION_ID_FIELDS,
    ANCHOR_SESSION_PARAM,
    ANCHOR_SESSION_PATH,
    ANCHOR_TASK_PATH,
    ANCHOR_TASK_STATES,
    ANCHOR_TASK_STATUS_PATH,
    ANCHOR_TASK_SUCCESS,
    LOG_ANCHOR_SESSION_NOT_ENDED,
    LOG_ANCHOR_SESSION_NOT_READ,
    MSG_ANCHOR_CREDITS_NOT_A_COST,
    MSG_ANCHOR_HTTP_FAILURE,
    MSG_ANCHOR_SESSION_ANOTHER,
    MSG_ANCHOR_SESSION_NO_CREDITS,
    MSG_ANCHOR_SESSION_NOT_AN_OBJECT,
    MSG_ANCHOR_SESSION_NOT_THE_TASKS,
)
from web_router.exceptions import DeadlineExceededError, ProviderError
from web_router.providers._cost import stated_cost
from web_router.providers._http import HttpBrowseProvider
from web_router.providers._utils import build_payload, nonempty_text, structured_answer
from web_router.types import BrowseRequest, BrowseResponse, JobState
from web_router.types_browse import BrowseProgress

_CLEANUP_ERRORS = (ProviderError, DeadlineExceededError, httpx.HTTPError)
"""What ending a finished task's session may raise without losing its answer: an error answer, the deadline,
or a connection that dropped."""

_UNREADABLE = (*_CLEANUP_ERRORS, httpx.InvalidURL, OSError, ImportError, ValueError, RuntimeError)
"""What reading an ended session back may raise without losing the task's answer.

The same, and what is the read's own: a body that is not JSON (``ValueError``), a read there is no time for or
that is late (``TimeoutError``, an ``OSError``), no thread to make a sync read in (``RuntimeError``), and a
second client that cannot be built. That is a certificate file that cannot be read (``OSError``), or a proxy
httpx cannot use (``httpx.InvalidURL``, ``ImportError``, ``ValueError``). Anything else is a fault in this code
and is let out, where hiding it would leave every answer without a cost and nobody the wiser.
"""

_CREDITS = re.compile(ANCHOR_CREDITS_PATTERN)

logger = logging.getLogger(__name__)


class AnchorBrowseProvider(HttpBrowseProvider):
    """Runs browse tasks through Anchor's Perform Web Task, its hosted browser agent.

    A task is started asynchronously and polled by its ``workflow_id``. Anchor
    runs it in a browser session it opens for the task and leaves that session
    running once the task is over, billed until it times out, so this provider
    ends the session itself as soon as a poll finds the task finished. A task
    abandoned before then -- a caller whose wait ran out and never polled again
    -- leaves its session to Anchor's own timeout.

    A task's answer states no cost, and an ended session does: its creation,
    its seconds, its data and the task's AI steps. So once an answered task's
    session has ended it is read back, and the answer carries that figure as a
    reported ``cost_usd``. The read is best effort, as ending the session is:
    an answer is never lost for it, and waits for it only as long as the base
    class lets an answer wait for a call it can go without (:meth:`_optional`).
    So an answer whose session could not be read in that time states no cost.
    A task that failed or was cancelled has no answer to carry one. Nor does a
    task this provider did not start in a session Anchor opened for it -- one
    started elsewhere and picked up by its id, or one sent into a session of
    the caller's -- because that session may be charged for more than the
    task. What a start knew is kept until the task is seen to be over, so a
    task asked for again after that states no cost either. The session itself
    is not added to ``raw``: it names the account's key, and its own id under
    a plain ``id``, which nothing that shows ``raw`` to a model would take out.

    There is no endpoint to stop a task. Ending its session stops it, which is
    what :meth:`cancel` does; a task whose session Anchor has not reported yet
    cannot be cancelled.

    Anchor reports a task's step count but not its steps, so ``steps`` stays
    empty. The agent and model are reachable through ``provider_options``
    (``agent``, ``model``, ``provider``), as are Anchor's other task fields.
    """

    name: ClassVar[str] = PROVIDER_ANCHOR
    supported_parameters: ClassVar[frozenset[str]] = frozenset(ANCHOR_BROWSE_FIELDS)

    base_url: ClassVar[str] = ANCHOR_BASE_URL
    start_path: ClassVar[str] = ANCHOR_TASK_PATH
    status_path: ClassVar[str] = ANCHOR_TASK_STATUS_PATH
    session_path: ClassVar[str] = ANCHOR_SESSION_PATH
    env_api_key: ClassVar[str] = ENV_ANCHOR_API_KEY
    api_key_header: ClassVar[str] = ANCHOR_API_KEY_HEADER

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        # Tasks this provider stopped by ending their session. Anchor reports
        # such a task as an error like any other, so only this tells the two apart.
        self._cancelled: set[str] = set()
        # Tasks this provider started in a session Anchor opened for them, and has not yet
        # seen to be over: what such a session was charged is what the task cost. Any other
        # id -- one sent into a session of the caller's, or one started elsewhere -- states
        # no cost, because its session may be charged for more than the task.
        self._own_sessions: set[str] = set()

    def _start(self, request: BrowseRequest) -> BrowseProgress:
        return self._started(self._call("POST", self.start_path, self._build_payload(request)))

    async def _astart(self, request: BrowseRequest) -> BrowseProgress:
        return self._started(await self._acall("POST", self.start_path, self._build_payload(request)))

    def _fetch(self, request: BrowseRequest, job_id: str) -> BrowseProgress:
        task = _data(self._get(self._task_path(self.status_path, job_id)))
        progress = self._progress(request, job_id, self._state(task), task)
        if progress.state == "running":
            return progress
        # Over. The session is ended whatever became of the task; only an answer has a cost to carry.
        own, session = self._let_go(job_id), self._ended_session(task)
        if session and self._end(session) and progress.response is not None and self._measured(own, session):
            return _costed(progress, self._read(session))
        return progress

    async def _afetch(self, request: BrowseRequest, job_id: str) -> BrowseProgress:
        task = _data(await self._aget(self._task_path(self.status_path, job_id)))
        progress = self._progress(request, job_id, self._state(task), task)
        if progress.state == "running":
            return progress
        own, session = self._let_go(job_id), self._ended_session(task)
        if session and await self._aend(session) and progress.response is not None and self._measured(own, session):
            return _costed(progress, await self._aread(session))
        return progress

    def _end(self, session: str) -> bool:
        """End a finished task's session, and say whether Anchor confirmed it."""
        try:
            self._call("DELETE", self._session(session))
        except _CLEANUP_ERRORS as error:
            logger.debug(LOG_ANCHOR_SESSION_NOT_ENDED, session, _reason(error))
            return False
        return True

    async def _aend(self, session: str) -> bool:
        try:
            await self._acall("DELETE", self._session(session))
        except _CLEANUP_ERRORS as error:
            logger.debug(LOG_ANCHOR_SESSION_NOT_ENDED, session, _reason(error))
            return False
        return True

    def _let_go(self, job_id: str) -> bool:
        """Whether this provider started ``job_id`` in a session Anchor opened for it, asked as the task is over.

        The record of that start is let go here. So a provider that lives on holds the tasks still going, not
        every task it ever ran, and asked again for the same task this says no.
        """
        own = job_id in self._own_sessions
        self._own_sessions.discard(job_id)
        return own

    def _measured(self, own: bool, session: str) -> bool:
        """``own``, with a debug log where it is not: what ``session`` was charged is then not read as a cost."""
        if not own:
            logger.debug(LOG_ANCHOR_SESSION_NOT_READ, session, MSG_ANCHOR_SESSION_NOT_THE_TASKS)
        return own

    def _read(self, session: str) -> dict[str, Any]:
        """What the ended session says its task cost, as an answer's cost fields; none when it cannot be read.

        The answer can go without it, so how long the read may take is the base class's to say, not set here.
        """
        try:
            return _cost_in(self._optional_get(self._session(session)), session)
        except _UNREADABLE as error:
            logger.debug(LOG_ANCHOR_SESSION_NOT_READ, session, _reason(error))
            return {}

    async def _aread(self, session: str) -> dict[str, Any]:
        try:
            return _cost_in(await self._aoptional_get(self._session(session)), session)
        except _UNREADABLE as error:
            logger.debug(LOG_ANCHOR_SESSION_NOT_READ, session, _reason(error))
            return {}

    def _ended_session(self, task: dict[str, Any]) -> str | None:
        # Ending the session is best effort: the task is over, and an answer it
        # was billed for must not be lost to a failed cleanup. A session left
        # running ends at Anchor's own timeout.
        session_id = task.get("sessionId")
        return str(session_id) if session_id else None

    def _cancel(self, job_id: str) -> bool:
        task = _data(self._get(self._task_path(self.status_path, job_id)))
        session_id = task.get("sessionId")
        if self._state(task) != "running" or not session_id:
            return False
        self._call("DELETE", self._session(str(session_id)))
        self._cancelled.add(job_id)
        self._own_sessions.discard(job_id)  # no answer will come of it, so no cost to read
        return True

    async def _acancel(self, job_id: str) -> bool:
        task = _data(await self._aget(self._task_path(self.status_path, job_id)))
        session_id = task.get("sessionId")
        if self._state(task) != "running" or not session_id:
            return False
        await self._acall("DELETE", self._session(str(session_id)))
        self._cancelled.add(job_id)
        self._own_sessions.discard(job_id)
        return True

    def _build_payload(self, request: BrowseRequest) -> dict[str, Any]:
        # `async` is set after provider_options: a blocking call would answer
        # with no workflow id, leaving nothing to poll or cancel.
        return {**build_payload(request, ANCHOR_BROWSE_FIELDS, prompt=request.task), **ANCHOR_ASYNC_BODY}

    def _session(self, session_id: str) -> str:
        return self.session_path.format(session_id=quote(session_id, safe=""))

    def _started(self, reply: httpx.Response) -> BrowseProgress:
        task = _data(self._payload(reply))
        # A missing id surfaces here, at the malformed payload, rather than as a poll against an empty id later.
        job_id = str(task["workflow_id"])
        # Read off the request as it went out, whatever put the parameter there: the client's `params`, a hook.
        if ANCHOR_SESSION_PARAM not in reply.request.url.params:
            self._own_sessions.add(job_id)
        return BrowseProgress(job_id=job_id, state=self._state(task))

    def _state(self, task: dict[str, Any]) -> JobState:
        return self.state_of(str(task.get("status")), ANCHOR_TASK_STATES)

    def _progress(self, request: BrowseRequest, job_id: str, state: JobState, task: dict[str, Any]) -> BrowseProgress:
        if state == "failed":
            return BrowseProgress(job_id=job_id, state=state, detail=nonempty_text(task.get("error")))
        result = task.get("result")
        outcome = result if isinstance(result, dict) else {}
        if state == "completed" and outcome.get("status") != ANCHOR_TASK_SUCCESS:
            # The workflow ran but the agent did not finish: Anchor's own
            # COMPLETED, read as the failure -- or the cancel -- it reports.
            state = "cancelled" if job_id in self._cancelled else "failed"
            return BrowseProgress(
                job_id=job_id, state=state, detail=nonempty_text(outcome.get("error") or outcome.get("result"))
            )
        response = self._to_response(request, job_id, task, outcome) if state == "completed" else None
        return BrowseProgress(job_id=job_id, state=state, response=response)

    def _to_response(
        self, request: BrowseRequest, job_id: str, task: dict[str, Any], outcome: dict[str, Any]
    ) -> BrowseResponse:
        # The answer is a string either way; asked for a schema, it is that
        # schema's JSON as text, parsed here. One that does not parse stays prose.
        answer = nonempty_text(outcome.get("result"))
        structured = structured_answer(answer) if request.output_schema is not None else None
        return BrowseResponse(
            provider=self.name,
            task=request.task,
            answer=None if structured is not None else answer,
            structured=structured,
            request_id=job_id,
            raw=[task],
        )


def _data(payload: dict[str, Any]) -> dict[str, Any]:
    # Anchor wraps each answer in `data`; the task calls repeat its fields at the top level too.
    data = payload.get("data")
    return data if isinstance(data, dict) else payload


def _cost_in(reply: Any, session: str) -> dict[str, Any]:
    """An answer's cost fields, from the reply to a read of its ended ``session``.

    None when the reply states no cost for that session, with a debug log that says why, so that a reply that is
    no session, or another one's record, reads apart from a session with no figure to give.
    """
    record = _data(reply) if isinstance(reply, dict) else {}
    stated = _reported_cost(record) if session in _ids(record) else {}
    if not stated:
        logger.debug(LOG_ANCHOR_SESSION_NOT_READ, session, _no_cost(reply, session))
    return stated


def _ids(record: dict[str, Any]) -> list[Any]:
    """The ids a session record states for itself."""
    return [record.get(name) for name in ANCHOR_SESSION_ID_FIELDS]


def _no_cost(reply: Any, session: str) -> str:
    """Why ``reply`` states no cost for ``session``, in words that quote none of it."""
    if not isinstance(reply, dict):
        return MSG_ANCHOR_SESSION_NOT_AN_OBJECT
    record = _data(reply)
    if ANCHOR_CREDITS_FIELD not in record:
        return MSG_ANCHOR_SESSION_NO_CREDITS
    if session not in _ids(record):
        return MSG_ANCHOR_SESSION_ANOTHER
    return MSG_ANCHOR_CREDITS_NOT_A_COST


def _reason(error: BaseException) -> str:
    """Why ending a session or reading it back failed, in parts that cannot hold a credential.

    The error's type and, for an HTTP error, its status: never its message. An HTTP error's message quotes the
    reply, and a reply about a session can name the account's key.
    """
    kind, status = type(error).__name__, getattr(error, "status_code", None)
    return kind if status is None else MSG_ANCHOR_HTTP_FAILURE.format(error=kind, status=status)


def _costed(progress: BrowseProgress, cost: dict[str, Any]) -> BrowseProgress:
    """``progress``, its answer carrying ``cost``; as it came when there is none."""
    if not cost or progress.response is None:
        return progress
    return progress.model_copy(update={"response": progress.response.model_copy(update=cost)})


def _reported_cost(session: dict[str, Any]) -> dict[str, Any]:
    # Plain decimal text, or a number. A session still running reads "0.00000" and an ended one was charged for
    # its creation at least, so zero is not what a task cost: it states nothing.
    value = session.get(ANCHOR_CREDITS_FIELD)
    if isinstance(value, str):
        value = float(value) if _CREDITS.fullmatch(value) else None
    stated = stated_cost({ANCHOR_CREDITS_FIELD: value}, ANCHOR_CREDITS_FIELD)
    return stated if stated.get("cost_usd") else {}
