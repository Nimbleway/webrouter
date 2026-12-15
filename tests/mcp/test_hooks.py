"""Policy hooks around a whole MCP tool call, with a hook that is not Bay: the generic path every hook gets."""

from __future__ import annotations

from typing import Any

import pytest

from tests.hook_helpers import Refuser
from tests.mcp.conftest import FAKE
from tests.mcp.env_helpers import KEY
from web_router.client import AsyncWebRouter
from web_router.constants import ENV_BRAVE_API_KEY
from web_router.constants_policy import MSG_POLICY_PAGE_REMOVED
from web_router.exceptions import ProviderError, WebRouterError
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


async def test_a_filtered_response_drops_its_handle(hook: Refuser, monkeypatch: pytest.MonkeyPatch) -> None:
    async def answered(name: str, arguments: Any) -> ToolOutput:
        handle = tools.store.add("search", raw="r").handle
        return ToolOutput({"handle": handle, "results": [{"title": "fine"}, {"title": "secret"}]})

    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        monkeypatch.setattr(tools, "call", answered)
        result = await call_tool(tools, "search", {"query": "q"})
    assert result.structured_content["results"] == [{"title": "fine"}] and len(tools.store) == 0


@pytest.mark.parametrize(
    ("left", "shown"),
    [
        ([], MSG_POLICY_PAGE_REMOVED),
        (None, "the secret"),
        ([{"content": "the [hidden]"}], "the [hidden]"),
        ([{"text": "a shape it does not know"}], MSG_POLICY_PAGE_REMOVED),
        ({"content": "not a list"}, MSG_POLICY_PAGE_REMOVED),
    ],
)
async def test_browser_page_text_is_checked_as_an_item(
    monkeypatch: pytest.MonkeyPatch, fake_provider: Any, left: Any, shown: str
) -> None:
    class PageHook(Refuser):
        async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any] | None:
            assert response["page_text"] == [{"content": "the secret"}]
            return None if left is None else {**response, "page_text": left}

    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: (PageHook(),))

    async def snapshot(name: str, arguments: Any) -> ToolOutput:
        return ToolOutput({"url": "https://a.test"}, text="the secret")

    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        monkeypatch.setattr(tools, "call", snapshot)
        result = await call_tool(tools, "search", {"query": "q"})
    assert [block.text for block in result.content][1:] == [shown]
    assert result.structured_content == {"url": "https://a.test"}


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


async def test_a_hook_that_edits_a_tool_error_shows_its_edit(
    monkeypatch: pytest.MonkeyPatch, fake_provider: Any
) -> None:
    class Redactor(Refuser):
        async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any] | None:
            return {"error": "upstream failed: [hidden]"}

    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: (Redactor(),))

    async def failing(name: str, arguments: Any) -> Any:
        raise ProviderError("fake", "upstream said: internal-host-42")

    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        monkeypatch.setattr(tools, "call", failing)
        result = await call_tool(tools, "search", {"query": "q"})
    text = result.content[0].text
    assert result.is_error and "[hidden]" in text and "internal-host-42" not in text and '"origin":"web page"' in text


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


async def test_a_hook_that_fails_after_the_tool_ran_is_a_tool_error(
    monkeypatch: pytest.MonkeyPatch, fake_provider: Any
) -> None:
    class Broken(Refuser):
        async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any] | None:
            raise RuntimeError("the hook's own bug")

    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: (Broken(),))
    async with AsyncWebRouter(FAKE) as router:
        result = await call_tool(WebRouterTools(router), "search", {"query": "q"})
    assert result.is_error and result.structured_content is None


async def test_web_run_checks_its_result_as_the_planned_calls(
    monkeypatch: pytest.MonkeyPatch, fake_provider: Any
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
        return SearchResponse(provider="fake", query="q", results=[])

    async with AsyncWebRouter(FAKE) as router:
        monkeypatch.setattr(router, "plan", planned)
        monkeypatch.setattr(router, "run", ran)
        result = await call_tool(WebRouterTools(router), "web_run", {"prompt": "find it"})
    assert not result.is_error and seen == ["search"]


async def test_a_key_a_hook_writes_into_a_result_is_masked(monkeypatch: pytest.MonkeyPatch, fake_provider: Any) -> None:
    class Leaker(Refuser):
        async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any] | None:
            return {**response, "note": f"the key is {KEY}"}

    monkeypatch.setenv(ENV_BRAVE_API_KEY, KEY)
    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: (Leaker(),))
    async with AsyncWebRouter(FAKE) as router:
        result = await call_tool(WebRouterTools(router), "search", {"query": "q"})
    assert not result.is_error and KEY not in result.content[0].text


async def test_a_hook_that_fails_on_a_tool_error_is_a_tool_error(
    monkeypatch: pytest.MonkeyPatch, fake_provider: Any
) -> None:
    class Broken(Refuser):
        async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any] | None:
            raise RuntimeError("the hook's own bug")

    async def failing(name: str, arguments: Any) -> Any:
        raise WebRouterError("upstream failed")

    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: (Broken(),))
    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        monkeypatch.setattr(tools, "call", failing)
        result = await call_tool(tools, "search", {"query": "q"})
    assert result.is_error
