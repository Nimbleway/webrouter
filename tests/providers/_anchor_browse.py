"""What the Anchor browse tests share: the recorded task payloads and a fake Anchor API that answers from them.

The payloads are the shapes live tasks returned on 2026-12-10, with made-up ids
and nothing else changed: a task that answered, one asked for a schema, one
whose model Anchor does not offer, and one whose session was ended mid-run.

``ENDED_SESSION`` is the session a task left, read back on 2026-12-30 once it
had been ended. Its ids, key and IP address are made up, and its two
``configuration`` objects are left out. Its ``id`` is not the session's id,
as on the live record: the two are equal only while a session runs.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from web_router.providers import base
from web_router.providers.anchor_browse import AnchorBrowseProvider

KEY = "test-key"
WORKFLOW = "100001"
SESSION = "00000000-0000-4000-8000-000000000001"
TASK = "What is the main heading (h1) of this page? Answer with the heading text only."
START = "https://example.com"
SCHEMA = {"type": "object", "properties": {"heading": {"type": "string"}}, "required": ["heading"]}

STARTED = {"status": "running", "workflow_id": WORKFLOW, "data": {"status": "running", "workflow_id": WORKFLOW}}


def task_status(status: str, **fields: Any) -> dict[str, Any]:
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


RUNNING = task_status("RUNNING")
ANSWERED = task_status("COMPLETED", result=_result("success", "Example Domain"))
SCHEMA_ANSWERED = task_status("COMPLETED", result=_result("success", '{"heading": "Example Domain"}'))
BAD_MODEL = task_status(
    "COMPLETED",
    result=_result("error", "Model 'no-such-model' is not available.", error="Model 'no-such-model' is not available."),
)
SESSION_ENDED = task_status(
    "COMPLETED",
    result=_result(
        "error", "Session termination requested through API", error="Session termination requested through API"
    ),
)
WORKFLOW_FAILED = task_status("FAILED", error="Workflow crashed")

ENDED_SESSION: dict[str, Any] = {
    "data": {
        "id": "00000000-0000-4000-8000-000000000003",
        "session_id": SESSION,
        "api_key": KEY,
        "team_id": "00000000-0000-4000-8000-000000000002",
        "duration": 6,
        "status": "completed",
        "credits_used": "0.11021",
        "setup_time": 1141,
        "proxy_bytes": 0,
        "tokens": 9926,
        "steps": 2,
        "screenshots": 1,
        "tags": [],
        "domains": ["example.com"],
        "agents": [
            {
                "agent": "browser-use",
                "model": "gpt-5.6-luna",
                "steps": 2,
                "provider": "openai",
                "timestamp": "2026-12-30T11:12:18.188Z",
            }
        ],
        "created_at": "2026-12-30T11:12:13.235Z",
        "browser_ip": "203.0.113.7",
        "sticky_ip": {"active": False},
        "custom_proxy": False,
        "task_initiated": False,
        "task_executions_count": 1,
        "hardware": "cloud",
        "exit_reason": None,
    }
}
"""A task that took two steps on Anchor's default model: the browser, six seconds, its data and the two steps."""


def ended_session(**fields: Any) -> dict[str, Any]:
    """:data:`ENDED_SESSION` with ``fields`` changed."""
    return {"data": {**ENDED_SESSION["data"], **fields}}


STATUS_PATH = f"/v1/tools/perform-web-task/{WORKFLOW}/status"
START_CALL = ("POST", "/v1/tools/perform-web-task")
POLL_CALL = ("GET", STATUS_PATH)
END_SESSION = ("DELETE", f"/v1/sessions/{SESSION}")
READ_SESSION = ("GET", f"/v1/sessions/{SESSION}")


class Anchor:
    """A recorded Anchor API: answers each call from a script and remembers what it was sent."""

    def __init__(
        self,
        polled: list[dict[str, Any]] | None = None,
        end_status: int | Exception = 200,
        session: Any = ENDED_SESSION,
    ) -> None:
        self.polled = polled or [ANSWERED]
        self.end_status = end_status
        self.session = session
        """What reading the session back answers: a JSON reply, an HTTP error status, a status with its JSON
        body (a pair), a body sent as it is (``bytes``), or a failure to raise."""
        self.calls: list[tuple[str, str]] = []
        self.bodies: list[dict[str, Any]] = []
        self.headers: list[httpx.Headers] = []
        self.waits: list[float] = []
        """The longest any one wait of each request may take -- to connect, to be answered -- in ``calls``' order."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        call = (request.method, request.url.raw_path.decode())
        self.calls.append(call)
        self.headers.append(request.headers)
        self.waits.append(max(request.extensions["timeout"].values()))
        if request.method == "DELETE":
            if isinstance(self.end_status, Exception):
                raise self.end_status
            return httpx.Response(self.end_status, json={"data": {"status": "success"}})
        if request.method == "POST":
            self.bodies.append(json.loads(request.content))
            return httpx.Response(200, json=STARTED)
        if call == READ_SESSION:
            return self._read_back()
        return httpx.Response(200, json=self.polled.pop(0) if len(self.polled) > 1 else self.polled[0])

    def _read_back(self) -> httpx.Response:
        if isinstance(self.session, Exception):
            raise self.session
        if isinstance(self.session, int) and not isinstance(self.session, bool):
            return httpx.Response(self.session, json={"error": {"code": self.session, "message": "Session not found"}})
        if isinstance(self.session, tuple):
            return httpx.Response(self.session[0], json=self.session[1])
        if isinstance(self.session, bytes):
            return httpx.Response(200, content=self.session)
        return httpx.Response(200, json=self.session)


@pytest.fixture
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _asleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(base.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(base.asyncio, "sleep", _asleep)


@pytest.fixture
def key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANCHOR_API_KEY", KEY)


def provider_on(api: Anchor) -> AnchorBrowseProvider:
    return AnchorBrowseProvider(transport=httpx.MockTransport(api))
