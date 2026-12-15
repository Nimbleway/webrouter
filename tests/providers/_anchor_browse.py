"""What the Anchor browse tests share: the recorded task payloads and a fake Anchor API that answers from them.

The payloads are the shapes live tasks returned on 2026-12-10, with made-up ids
and nothing else changed: a task that answered, one asked for a schema, one
whose model Anchor does not offer, and one whose session was ended mid-run.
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


class Anchor:
    """A recorded Anchor API: answers each call from a script and remembers what it was sent."""

    def __init__(self, polled: list[dict[str, Any]] | None = None, end_status: int | Exception = 200) -> None:
        self.polled = polled or [ANSWERED]
        self.end_status = end_status
        self.calls: list[tuple[str, str]] = []
        self.bodies: list[dict[str, Any]] = []
        self.headers: list[httpx.Headers] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.raw_path.decode()))
        self.headers.append(request.headers)
        if request.method == "DELETE":
            if isinstance(self.end_status, Exception):
                raise self.end_status
            return httpx.Response(self.end_status, json={"data": {"status": "success"}})
        if request.method == "POST":
            self.bodies.append(json.loads(request.content))
            return httpx.Response(200, json=STARTED)
        return httpx.Response(200, json=self.polled.pop(0) if len(self.polled) > 1 else self.polled[0])


STATUS_PATH = f"/v1/tools/perform-web-task/{WORKFLOW}/status"
START_CALL = ("POST", "/v1/tools/perform-web-task")
POLL_CALL = ("GET", STATUS_PATH)
END_SESSION = ("DELETE", f"/v1/sessions/{SESSION}")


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
