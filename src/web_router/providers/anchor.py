"""Anchor Browser provider, over the Sessions API and Perform Web Task.

Browser sessions (:class:`AnchorBrowserProvider`) and browse tasks
(:class:`AnchorBrowseProvider`). Talks to the REST endpoints directly rather
than through the ``anchorbrowser`` SDK: web-router opens, asks about and ends a
session, and starts, polls and stops a task, which an SDK dependency would not
simplify. Install with the ``all`` extra.
Reads ``ANCHOR_API_KEY`` unless a key is passed explicitly.

The browse task's mapping (``start_url``, ``output_schema``, ``max_steps``), its
states, and the session it leaves running were checked against live tasks on
2026-12-10; see ``tests/providers/test_anchor_browse.py``.

The rest of this note is about browser sessions.

``timeout`` and ``idle_timeout`` are mapped and unconfirmed against a live call,
as before. ``stealth``, ``solve_captchas`` and ``proxy_country`` were read from
https://docs.anchorbrowser.io/essentials/stealth and
https://docs.anchorbrowser.io/advanced/proxy on 2026-09-24, and checked live on
2026-12-10. The live integration test in ``tests/providers/test_anchor_browser.py``
opens a session with all three and gets past a Cloudflare challenge page; it
cannot tell whether stealth or the CAPTCHA solver cleared it, and it does not
check the exit country. ``proxy_country`` was confirmed by a separate session
that exited from the requested country on 2026-12-10.
Anchor's docs describe one stealth tier (``extra_stealth``), not two,
so ``stealth="low"`` and ``stealth="high"`` send the same field; nothing in the
docs distinguishes a stronger level. The docs say extra stealth is silently
turned off by Anchor when its proxy is not active, so ``stealth`` in
``{"low", "high"}`` requires ``proxy_country`` here -- without that
co-requirement, a caller asking for stealth would silently get none. Anchor's
proxy guide shows an optional ``type`` field (example: ``"anchor_residential"``)
that is not required, so it is left unmapped. ``profile`` (a profile's name)
and ``persist_profile`` map onto ``browser.profile``, and the session's
``live_view_url`` is its control URL -- checked live on 2026-10-20. Viewport
and headless mode are still reachable only through ``provider_options`` --
mapping one properly is a welcome PR, see CONTRIBUTING.md.
"""

from __future__ import annotations

import contextlib
import json
import math
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, ClassVar
from urllib.parse import quote

from pydantic import SecretStr

from web_router.constants import ENV_ANCHOR_API_KEY, PROVIDER_ANCHOR
from web_router.constants_anchor import (
    ANCHOR_API_KEY_HEADER,
    ANCHOR_ASYNC_BODY,
    ANCHOR_BASE_URL,
    ANCHOR_BROWSE_FIELDS,
    ANCHOR_CONTROL_URL_FIELD,
    ANCHOR_FIELDS,
    ANCHOR_OPEN_PATH,
    ANCHOR_PROXY_COUNTRIES,
    ANCHOR_SECONDS_PER_MINUTE,
    ANCHOR_SESSION_PATH,
    ANCHOR_SESSION_STATES,
    ANCHOR_STEALTH,
    ANCHOR_TASK_PATH,
    ANCHOR_TASK_STATES,
    ANCHOR_TASK_STATUS_PATH,
    ANCHOR_TASK_SUCCESS,
)
from web_router.exceptions import DeadlineExceededError, ProviderError
from web_router.providers._http import HttpBrowseProvider, HttpBrowserProvider, ReleaseMethod
from web_router.providers._utils import build_browser_payload, build_payload
from web_router.types import (
    BrowseRequest,
    BrowseResponse,
    BrowserRequest,
    BrowserSession,
    BrowserState,
    JobState,
    StealthLevel,
)
from web_router.types_browse import BrowseProgress


def _minutes(seconds: float) -> int:
    # Rounded up, so a session never ends before the caller asked it to; Anchor
    # takes whole minutes only.
    return math.ceil(seconds / ANCHOR_SECONDS_PER_MINUTE)


class AnchorBrowserProvider(HttpBrowserProvider):
    """Opens cloud browser sessions through the Anchor Browser Sessions API.

    Anchor runs a session headful and records it unless told otherwise. Unset
    means unset, so neither is switched off on the caller's behalf; pass
    ``provider_options`` to change either.
    """

    name: ClassVar[str] = PROVIDER_ANCHOR
    supported_parameters: ClassVar[frozenset[str]] = frozenset(
        {"timeout", "idle_timeout", "stealth", "solve_captchas", "proxy_country", "profile", "persist_profile"}
    )
    stealth_levels: ClassVar[frozenset[StealthLevel]] = frozenset(ANCHOR_STEALTH)
    proxy_countries: ClassVar[frozenset[str] | None] = ANCHOR_PROXY_COUNTRIES
    co_requirements: ClassVar[Mapping[str, Mapping[Any, frozenset[str]]]] = MappingProxyType(
        {
            "stealth": {"low": frozenset({"proxy_country"}), "high": frozenset({"proxy_country"})},
            **HttpBrowserProvider.co_requirements,
        }
    )
    """Anchor turns extra stealth off on its own unless the proxy is active; asking for it without a
    country would silently get none. Saving a profile needs the profile's name."""

    base_url: ClassVar[str] = ANCHOR_BASE_URL
    open_path: ClassVar[str] = ANCHOR_OPEN_PATH
    release_path: ClassVar[str] = ANCHOR_SESSION_PATH
    status_path: ClassVar[str] = ANCHOR_SESSION_PATH
    release_method: ClassVar[ReleaseMethod] = "DELETE"
    env_api_key: ClassVar[str] = ENV_ANCHOR_API_KEY
    api_key_header: ClassVar[str] = ANCHOR_API_KEY_HEADER

    def _build_payload(self, request: BrowserRequest) -> dict[str, Any]:
        return build_browser_payload(request, ANCHOR_FIELDS, _minutes)

    def _to_session(self, request: BrowserRequest, payload: dict[str, Any]) -> BrowserSession:
        data = payload["data"]
        # Anchor reports no expiry, so `expires_at` stays unset. Its live view is
        # interactive unless the session was opened read-only, so it is the
        # control URL, never `live_view_url`.
        return BrowserSession(
            provider=self.name,
            session_id=data["id"],
            cdp_url=SecretStr(data["cdp_url"]),
            control_url=self._secret_field(data, ANCHOR_CONTROL_URL_FIELD),
            raw=payload,
        )

    def _fetch(self, session_id: str) -> BrowserState:
        return self._state(self._get(self._session_path(session_id, self.status_path)))

    async def _afetch(self, session_id: str) -> BrowserState:
        return self._state(await self._aget(self._session_path(session_id, self.status_path)))

    def _orphan_id(self, payload: dict[str, Any]) -> str | None:
        # Anchor wraps every answer in `data`, so the id is one level below
        # where the base class looks for it.
        data = payload.get("data")
        return super()._orphan_id(data) if isinstance(data, dict) else None

    def _state(self, payload: dict[str, Any]) -> BrowserState:
        return self.state_of(payload["data"]["status"], ANCHOR_SESSION_STATES)


class AnchorBrowseProvider(HttpBrowseProvider):
    """Runs browse tasks through Anchor's Perform Web Task, its hosted browser agent.

    A task is started asynchronously and polled by its ``workflow_id``. Anchor
    runs it in a browser session it opens for the task and leaves that session
    running once the task is over, billed until it times out, so this provider
    ends the session itself as soon as a poll finds the task finished. A task
    abandoned before then -- a caller whose wait ran out and never polled again
    -- leaves its session to Anchor's own timeout.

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

    def _start(self, request: BrowseRequest) -> BrowseProgress:
        return self._started(self._post(self.start_path, self._build_payload(request)))

    async def _astart(self, request: BrowseRequest) -> BrowseProgress:
        return self._started(await self._apost(self.start_path, self._build_payload(request)))

    def _fetch(self, request: BrowseRequest, job_id: str) -> BrowseProgress:
        task = _data(self._get(self._task_path(self.status_path, job_id)))
        progress = self._progress(request, job_id, self._state(task), task)
        if progress.state != "running" and (session := self._ended_session(task)):
            with contextlib.suppress(ProviderError, DeadlineExceededError):
                self._call("DELETE", session)
        return progress

    async def _afetch(self, request: BrowseRequest, job_id: str) -> BrowseProgress:
        task = _data(await self._aget(self._task_path(self.status_path, job_id)))
        progress = self._progress(request, job_id, self._state(task), task)
        if progress.state != "running" and (session := self._ended_session(task)):
            with contextlib.suppress(ProviderError, DeadlineExceededError):
                await self._acall("DELETE", session)
        return progress

    def _ended_session(self, task: dict[str, Any]) -> str | None:
        # Ending the session is best effort: the task is over, and an answer it
        # was billed for must not be lost to a failed cleanup. A session left
        # running ends at Anchor's own timeout.
        session_id = task.get("sessionId")
        return self._session(str(session_id)) if session_id else None

    def _cancel(self, job_id: str) -> bool:
        task = _data(self._get(self._task_path(self.status_path, job_id)))
        session_id = task.get("sessionId")
        if self._state(task) != "running" or not session_id:
            return False
        self._call("DELETE", self._session(str(session_id)))
        self._cancelled.add(job_id)
        return True

    async def _acancel(self, job_id: str) -> bool:
        task = _data(await self._aget(self._task_path(self.status_path, job_id)))
        session_id = task.get("sessionId")
        if self._state(task) != "running" or not session_id:
            return False
        await self._acall("DELETE", self._session(str(session_id)))
        self._cancelled.add(job_id)
        return True

    def _build_payload(self, request: BrowseRequest) -> dict[str, Any]:
        # `async` is set after provider_options: a blocking call would answer
        # with no workflow id, leaving nothing to poll or cancel.
        return {**build_payload(request, ANCHOR_BROWSE_FIELDS, prompt=request.task), **ANCHOR_ASYNC_BODY}

    def _session(self, session_id: str) -> str:
        return self.session_path.format(session_id=quote(session_id, safe=""))

    def _started(self, payload: dict[str, Any]) -> BrowseProgress:
        task = _data(payload)
        # A missing id surfaces here, at the malformed payload, rather than as a poll against an empty id later.
        return BrowseProgress(job_id=str(task["workflow_id"]), state=self._state(task))

    def _state(self, task: dict[str, Any]) -> JobState:
        return self.state_of(str(task.get("status")), ANCHOR_TASK_STATES)

    def _progress(self, request: BrowseRequest, job_id: str, state: JobState, task: dict[str, Any]) -> BrowseProgress:
        if state == "failed":
            return BrowseProgress(job_id=job_id, state=state, detail=_text(task.get("error")))
        result = task.get("result")
        outcome = result if isinstance(result, dict) else {}
        if state == "completed" and outcome.get("status") != ANCHOR_TASK_SUCCESS:
            # The workflow ran but the agent did not finish: Anchor's own
            # COMPLETED, read as the failure -- or the cancel -- it reports.
            state = "cancelled" if job_id in self._cancelled else "failed"
            return BrowseProgress(
                job_id=job_id, state=state, detail=_text(outcome.get("error") or outcome.get("result"))
            )
        response = self._to_response(request, job_id, task, outcome) if state == "completed" else None
        return BrowseProgress(job_id=job_id, state=state, response=response)

    def _to_response(
        self, request: BrowseRequest, job_id: str, task: dict[str, Any], outcome: dict[str, Any]
    ) -> BrowseResponse:
        # The answer is a string either way; asked for a schema, it is that
        # schema's JSON as text, parsed here. One that does not parse stays prose.
        answer = _text(outcome.get("result"))
        structured = _structured(answer) if request.output_schema is not None else None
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


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _structured(answer: str | None) -> dict[str, Any] | list[Any] | None:
    if answer is None:
        return None
    try:
        parsed = json.loads(answer)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, (dict, list)) else None
