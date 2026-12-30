"""A policy hook the test steers, and the fake backends whose results it judges."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Coroutine
from typing import Any

import pytest

from tests.mcp.conftest import FAKE
from web_router import PolicyError
from web_router.client import AsyncWebRouter
from web_router.exceptions_policy import PolicyUnavailableError
from web_router.hooks import PolicyCall
from web_router.mcp.tools import WebRouterTools
from web_router.types import ExtractedDocument, ExtractResponse, ResearchProgress, ResearchResponse

URL = "https://example.com/page"
BODY = "the page body"
PAGE = ExtractedDocument(url=URL, title="T", content=BODY, format="markdown")


class Judge:
    """Gives no decision while ``down``, or to the method it names.

    Then refuses ``method`` or a response that holds ``word``, edits ``edits``' responses, or filters every one.
    """

    fail_open = False

    def __init__(self) -> None:
        self.down: bool | str = True
        self.method, self.word, self.filters, self.edits = "", "", False, ""
        self.checked: list[str] = []
        self.held: tuple[str, asyncio.Event] | None = None

    async def holding(self, word: str, call: Coroutine[Any, Any, Any]) -> tuple[asyncio.Task[Any], asyncio.Event]:
        """``call`` started, and the event its first check of a response that holds ``word`` now waits for."""
        go = asyncio.Event()
        self.held = word, go
        task = asyncio.create_task(call)
        async with asyncio.timeout(5):
            while self.held:
                await asyncio.sleep(0)
        return task, go

    async def before_call(self, call: PolicyCall) -> None:
        return None

    async def after_call(self, call: PolicyCall, response: dict[str, Any]) -> dict[str, Any] | None:
        self.checked.append(call.method)
        if self.held and self.held[0] in str(response):
            go, self.held = self.held[1], None
            await go.wait()
        if self.down in (True, call.method):
            raise PolicyUnavailableError("no answer")
        if call.method == self.method or (self.word and self.word in str(response)):
            raise PolicyError("refused")
        if call.method == self.edits:
            return {"raw": "edited"}
        return {**response, "documents": []} if self.filters else None


@pytest.fixture
def judge(monkeypatch: pytest.MonkeyPatch) -> Judge:
    hook = Judge()
    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: (hook,))
    return hook


@pytest.fixture
def raw() -> Any:
    """The backend's payload."""
    return [{"markdown": BODY}]


@pytest.fixture
async def tools(
    monkeypatch: pytest.MonkeyPatch, fake_extract_provider: Any, fake_research_provider: Any, raw: Any
) -> AsyncIterator[WebRouterTools]:
    """A server whose backends read one page and write one report, after ``polls_before_done`` polls."""
    read = ExtractResponse(provider="fake", documents=[PAGE], raw=raw)
    report = ResearchResponse(provider="fake", query="q", answer=BODY, raw=[{"report": BODY}])
    done = ResearchProgress(job_id="job-1", state="completed", response=report)
    going = ResearchProgress(job_id="job-1", state="running")
    monkeypatch.setattr(fake_extract_provider, "_respond", lambda self, request, urls: read)
    monkeypatch.setattr(
        fake_research_provider, "_progress", lambda self, _: going if self.polls < self.polls_before_done else done
    )
    async with AsyncWebRouter(FAKE) as router:
        yield WebRouterTools(router)
