"""Policy hooks around a whole MCP tool call, with a hook that is not Bay: the generic path every hook gets."""

from __future__ import annotations

from typing import Any

import pytest

from tests.hook_helpers import Refuser
from tests.mcp.conftest import FAKE
from web_router.client import AsyncWebRouter
from web_router.exceptions import WebRouterError
from web_router.exceptions_policy import PolicyUnavailableError
from web_router.mcp.raw_tool import MIN_PAGE_CHARS
from web_router.mcp.server import call_tool
from web_router.mcp.shaping import ToolOutput
from web_router.mcp.tools import WebRouterTools
from web_router.routing.plan_type import Plan
from web_router.types import SearchResponse


@pytest.fixture
def hook(monkeypatch: pytest.MonkeyPatch, fake_provider: Any) -> Refuser:
    refuser = Refuser()
    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: (refuser,))
    return refuser


async def test_a_refused_call_is_a_tool_error_and_never_runs(hook: Refuser, monkeypatch: pytest.MonkeyPatch) -> None:
    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        result = await call_tool(tools, "search", {"query": "a secret"})
    assert result.is_error and "secret in the call" in result.content[0].text and len(tools.store) == 0
    assert hook.calls[0].method == "search" and hook.calls[0].data == {
        "tool": "search",
        "arguments": {"query": "a secret"},
    }


async def test_a_refused_response_keeps_no_handle(hook: Refuser, monkeypatch: pytest.MonkeyPatch) -> None:
    async def answered(name: str, arguments: Any) -> ToolOutput:
        return ToolOutput({"handle": tools.store.add("search", raw="r").handle, "answer": "the secret"})

    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        monkeypatch.setattr(tools, "call", answered)
        result = await call_tool(tools, "search", {"query": "q"})
    assert result.is_error and len(tools.store) == 0


class AnswersLate(Refuser):
    """Allows each call; the first result check gets no answer, later ones are allowed."""

    async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any] | None:
        self.answered = getattr(self, "answered", 0) + 1
        if self.answered == 1:
            raise PolicyUnavailableError("no answer")
        return None


async def test_a_job_whose_result_check_got_no_answer_is_polled_again(
    fake_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    late = AnswersLate()
    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: (late,))

    async def finished(name: str, arguments: Any) -> ToolOutput:
        found = tools.record(name, arguments)  # as the poll itself looks the job up
        return ToolOutput({"handle": found.handle, "answer": "the paid answer"})

    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        record = tools.store.add("research", raw={"answer": "the paid answer"}, job="a job")  # type: ignore[arg-type]
        monkeypatch.setattr(tools, "call", finished)
        first = await call_tool(tools, "research_status", {"handle": record.handle})
        again = await call_tool(tools, "research_status", {"handle": record.handle})
    assert first.is_error and not again.is_error and "the paid answer" in again.content[0].text


async def test_a_filtered_response_drops_its_handle(hook: Refuser, monkeypatch: pytest.MonkeyPatch) -> None:
    async def answered(name: str, arguments: Any) -> ToolOutput:
        handle = tools.store.add("search", raw="r").handle
        return ToolOutput({"handle": handle, "results": [{"title": "fine"}, {"title": "secret"}]})

    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        monkeypatch.setattr(tools, "call", answered)
        result = await call_tool(tools, "search", {"query": "q"})
    assert result.structured_content["results"] == [{"title": "fine"}] and len(tools.store) == 0


async def test_a_tool_the_server_does_not_serve_is_never_checked(hook: Refuser) -> None:
    async with AsyncWebRouter(FAKE) as router:
        result = await call_tool(WebRouterTools(router), "no_such_tool", {})
    assert result.is_error and hook.calls == []


async def test_a_refused_tool_error_does_not_reach_the_model(hook: Refuser, monkeypatch: pytest.MonkeyPatch) -> None:
    async def failing(name: str, arguments: Any) -> Any:
        raise WebRouterError("upstream said: the secret is out")

    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        monkeypatch.setattr(tools, "call", failing)
        result = await call_tool(tools, "search", {"query": "q"})
    assert result.is_error and "secret in the response" in str(result) and "is out" not in str(result)


@pytest.mark.parametrize(("poll", "gone"), [("research_status", True), ("browse_status", False)])
async def test_a_refused_poll_drops_only_its_own_job(
    hook: Refuser, monkeypatch: pytest.MonkeyPatch, poll: str, gone: bool
) -> None:
    async def failing(name: str, arguments: Any) -> Any:
        raise WebRouterError("job failed: the secret is out")

    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        record = tools.store.add("research", raw={"page": "kept"}, job="a job")  # type: ignore[arg-type]
        monkeypatch.setattr(tools, "call", failing)
        result = await call_tool(tools, poll, {"handle": record.handle})
    kept = tools.store.get(record.handle)
    assert result.is_error and (kept is None) == gone


async def test_a_page_of_fetch_raw_is_checked_with_the_whole_payload(hook: Refuser) -> None:
    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        handle = tools.store.add("search", raw={"note": "the secret"}).handle
        result = await call_tool(tools, "fetch_raw", {"handle": handle, "offset": 0, "max_chars": MIN_PAGE_CHARS})
    assert result.is_error and "secret in the response" in result.content[0].text and len(tools.store) == 0


@pytest.mark.parametrize("raw", [None, {"note": "clean"}], ids=["text only", "with a payload"])
@pytest.mark.parametrize(("ends", "refused"), [("the secret", True), ("the end", False)])
async def test_a_page_of_read_text_is_checked_with_the_whole_text(
    hook: Refuser, raw: Any, ends: str, refused: bool
) -> None:
    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        handle = tools.store.add("browser_read", raw=raw, text=f"{'word ' * MIN_PAGE_CHARS}{ends}").handle
        asked = {"handle": handle, "text": True, "offset": 0, "max_chars": MIN_PAGE_CHARS}
        result = await call_tool(tools, "fetch_raw", asked)
    assert bool(result.is_error) == refused and (len(tools.store) == 0) == refused
    assert not refused or "secret in the response" in result.content[0].text


async def test_web_run_checks_the_call_its_plan_will_run(hook: Refuser, monkeypatch: pytest.MonkeyPatch) -> None:
    async def planned(prompt: str, **options: Any) -> Plan:
        return Plan(prompt=prompt, tool="search", params={"query": "the secret the plan added"})

    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        monkeypatch.setattr(router, "plan", planned)
        monkeypatch.setattr(router, "run", lambda *args, **options: pytest.fail("the planned call ran"))
        result = await call_tool(tools, "web_run", {"prompt": "find it"})
    assert result.is_error and "Blocked by your organization's policy" in result.content[0].text
    assert [call.method for call in hook.calls] == ["web_run", "search"]
    assert hook.calls[0].id == hook.calls[1].id  # one tool call, one id
    assert hook.calls[1].data == {"tool": "search", "arguments": {"query": "the secret the plan added"}}


@pytest.mark.parametrize("fails", [False, True])
async def test_web_run_checks_its_result_as_the_planned_calls(
    monkeypatch: pytest.MonkeyPatch, fake_provider: Any, fails: bool
) -> None:
    seen: list[str] = []

    class Recorder(Refuser):
        async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any] | None:
            seen.append(call.method)
            return None

    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: (Recorder(),))

    async def planned(prompt: str, **options: Any) -> Plan:
        return Plan(prompt=prompt, tool="search", params={"query": "q"})

    async def ran(plan: Plan, **options: Any) -> SearchResponse:
        if fails:
            raise WebRouterError("upstream failed")
        return SearchResponse(provider="fake", query="q", results=[])

    async with AsyncWebRouter(FAKE) as router:
        monkeypatch.setattr(router, "plan", planned)
        monkeypatch.setattr(router, "run", ran)
        result = await call_tool(WebRouterTools(router), "web_run", {"prompt": "find it"})
    assert result.is_error == fails and seen == ["search"]
