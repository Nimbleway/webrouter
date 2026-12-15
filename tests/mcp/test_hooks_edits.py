"""What a policy hook changes or breaks over MCP: the model reads its edits, masked, and its failures as tool errors."""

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
from web_router.mcp.server import call_tool
from web_router.mcp.shaping import ToolOutput
from web_router.mcp.tools import WebRouterTools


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


async def test_a_hook_that_edits_a_tool_error_shows_its_edit(
    monkeypatch: pytest.MonkeyPatch, fake_provider: Any
) -> None:
    class Redactor(Refuser):
        async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any] | None:
            return {"error": "upstream failed: [hidden] idk3y99x https://example.com/cb?token=s"}

    monkeypatch.setenv(ENV_BRAVE_API_KEY, "k3y99")  # short: masked in an error wherever it sits
    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: (Redactor(),))

    async def failing(name: str, arguments: Any) -> Any:
        raise ProviderError("fake", "upstream said: internal-host-42")

    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        monkeypatch.setattr(tools, "call", failing)
        result = await call_tool(tools, "search", {"query": "q"})
    text = result.content[0].text
    assert result.is_error and "[hidden]" in text and "internal-host-42" not in text and '"origin":"web page"' in text
    assert "k3y99" not in text and "token=s" not in text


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
