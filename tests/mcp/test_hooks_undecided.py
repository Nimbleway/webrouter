"""A result that has no policy decision yet: ``fetch_raw`` checks it before it shows it, and once is enough."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest

from tests.mcp.conftest import FAKE
from web_router import PolicyError
from web_router.client import AsyncWebRouter
from web_router.exceptions_policy import PolicyUnavailableError
from web_router.hooks import PolicyCall
from web_router.mcp.server import call_tool
from web_router.mcp.shaping import ToolOutput
from web_router.mcp.tools import WebRouterTools
from web_router.routing.plan_type import Plan
from web_router.types import ExtractedDocument, ExtractResponse

URL = "https://example.com/page"
BODY = "the page body"


class Judge:
    """Gives no decision while ``down``; then refuses a response that holds ``word``, or filters every one."""

    fail_open = False

    def __init__(self) -> None:
        self.down, self.word, self.filters = True, "", False
        self.checked: list[str] = []
        self.held: asyncio.Event | None = None

    async def before_call(self, call: PolicyCall) -> None:
        return None

    async def after_call(self, call: PolicyCall, response: dict[str, Any]) -> dict[str, Any] | None:
        self.checked.append(call.method)
        if response.get("status") == "running" and self.held:
            return await self.held.wait() and None  # allowed, once let go
        if self.down:
            raise PolicyUnavailableError("no answer")
        if self.word and self.word in str(response):
            raise PolicyError("refused")
        return {**response, "documents": []} if self.filters else None


@pytest.fixture
def judge(monkeypatch: pytest.MonkeyPatch) -> Judge:
    hook = Judge()
    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: (hook,))
    return hook


@pytest.fixture
def raw() -> list[dict[str, Any]] | None:
    """The backend's payload."""
    return [{"markdown": BODY}]


@pytest.fixture
async def tools(
    monkeypatch: pytest.MonkeyPatch, fake_extract_provider: Any, raw: list[dict[str, Any]] | None
) -> AsyncIterator[WebRouterTools]:
    """A server whose backend reads one page."""
    page = ExtractedDocument(url=URL, title="T", content=BODY, format="markdown")
    monkeypatch.setattr(
        fake_extract_provider,
        "_respond",
        lambda self, request, urls: ExtractResponse(provider="fake", documents=[page], raw=raw),
    )
    async with AsyncWebRouter(FAKE) as router:
        yield WebRouterTools(router)


async def extracted(tools: WebRouterTools) -> str:
    await call_tool(tools, "extract", {"urls": [URL]})
    return "extract-0001"


@pytest.mark.parametrize(
    ("raw", "asked"), [([{"markdown": BODY}], {}), (None, {"text": True})], ids=["payload", "text"]
)
@pytest.mark.parametrize("word", [URL, BODY], ids=["url", "content"])
async def test_fetch_raw_checks_a_result_with_no_decision_before_it_shows_it(
    judge: Judge, tools: WebRouterTools, word: str, asked: dict[str, Any]
) -> None:
    handle = await extracted(tools)
    judge.down, judge.word = False, word
    fetched = await call_tool(tools, "fetch_raw", {"handle": handle, **asked})
    assert fetched.is_error and BODY not in str(fetched)
    assert judge.checked == ["extract", "extract"] and tools.store.get(handle) is None


async def test_fetch_raw_refuses_a_result_its_check_changes(judge: Judge, tools: WebRouterTools) -> None:
    handle = await extracted(tools)
    judge.down, judge.filters = False, True
    fetched = await call_tool(tools, "fetch_raw", {"handle": handle})
    assert fetched.is_error and "part of this result was removed" in str(fetched)
    assert tools.store.get(handle) is None


async def test_a_result_is_checked_until_it_has_its_decision_and_not_after(judge: Judge, tools: WebRouterTools) -> None:
    handle = await extracted(tools)
    assert (await call_tool(tools, "fetch_raw", {"handle": handle})).is_error
    judge.down = False
    for _ in range(2):
        assert BODY in str(await call_tool(tools, "fetch_raw", {"handle": handle}))
    assert judge.checked == ["extract", "extract", "extract", "fetch_raw", "fetch_raw"]


async def test_a_result_with_its_decision_is_not_checked_again(judge: Judge, tools: WebRouterTools) -> None:
    judge.down = False
    assert BODY in str(await call_tool(tools, "fetch_raw", {"handle": await extracted(tools)}))
    assert judge.checked == ["extract", "fetch_raw"]


async def test_the_result_of_a_plan_is_checked_as_the_call_it_ran(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def planned(prompt: str, **options: Any) -> Plan:
        return Plan(prompt=prompt, tool="extract", params={"urls": [URL]})

    async def ran(plan: Plan, **options: Any) -> ExtractResponse:
        page = ExtractedDocument(url=URL, title="T", content=BODY, format="markdown")
        return ExtractResponse(provider="fake", documents=[page], raw=[{"markdown": BODY}])

    monkeypatch.setattr(tools.router, "plan", planned)
    monkeypatch.setattr(tools.router, "run", ran)
    await call_tool(tools, "web_run", {"prompt": "read it"})
    judge.down = False
    assert BODY in str(await call_tool(tools, "fetch_raw", {"handle": "web_run-0001"}))
    assert judge.checked == ["extract", "extract", "fetch_raw"]


def job(monkeypatch: pytest.MonkeyPatch, tools: WebRouterTools, *statuses: str) -> str:
    """A research job whose polls find ``statuses`` in turn, the report stored once one is not ``running``."""
    record, found, call = tools.store.add("research", job="a job"), iter(statuses), tools.call  # type: ignore[arg-type]

    async def poll(name: str, arguments: Any) -> Any:
        if name != "research_status":
            return await call(name, arguments)
        if (status := next(found)) != "running":
            record.raw = {"report": BODY}
        return ToolOutput({"handle": record.handle, "status": status})

    monkeypatch.setattr(tools, "call", poll)
    return record.handle


async def test_polls_with_no_decision_leave_one_check_of_the_report(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    handle = job(monkeypatch, tools, "running", "completed", "completed")
    for _ in range(3):
        await call_tool(tools, "research_status", {"handle": handle})
    judge.down, judge.checked = False, []
    assert BODY in str(await call_tool(tools, "fetch_raw", {"handle": handle}))
    assert judge.checked == ["research_status", "fetch_raw"]


@pytest.mark.parametrize("word", ["partial", "completed"])
async def test_each_result_of_a_job_with_no_decision_is_checked(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch, word: str
) -> None:
    handle = job(monkeypatch, tools, "partial", "completed")
    for _ in range(2):
        await call_tool(tools, "research_status", {"handle": handle})
    judge.down, judge.word = False, word
    fetched = await call_tool(tools, "fetch_raw", {"handle": handle})
    assert fetched.is_error and BODY not in str(fetched)


@pytest.mark.parametrize("order", [("running", "completed"), ("completed", "running")])
async def test_a_poll_that_passes_leaves_the_report_of_another_to_be_checked(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch, order: tuple[str, str]
) -> None:
    handle, judge.held = job(monkeypatch, tools, *order), asyncio.Event()
    polls = []
    for _ in order:
        polls.append(asyncio.create_task(call_tool(tools, "research_status", {"handle": handle})))
        while len(judge.checked) < len(polls):  # each check starts before the next poll
            await asyncio.sleep(0)
    judge.held.set()
    ended = dict(zip(order, await asyncio.gather(*polls), strict=True))
    judge.down, judge.word = False, "completed"
    fetched = await call_tool(tools, "fetch_raw", {"handle": handle})
    assert ended["completed"].is_error and not ended["running"].is_error
    assert fetched.is_error and BODY not in str(fetched)
