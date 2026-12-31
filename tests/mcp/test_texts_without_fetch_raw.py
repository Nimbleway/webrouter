"""What a server says before any call names fetch_raw only when it serves it."""

from __future__ import annotations

import pytest

from web_router.client import AsyncWebRouter
from web_router.constants import MCP_TOOL_BROWSER_READ, MCP_TOOL_FETCH_RAW
from web_router.constants_mcp_context import ENV_MCP_TOOLS
from web_router.constants_vendors_mcp import MCP_TOOL_CALL_VENDOR
from web_router.mcp.tools import WebRouterTools

pytestmark = pytest.mark.usefixtures("no_keys", "fake_live_data_provider")

WITH_RAW = "search,extract,research,research_status,call_data_api,browser_*,fetch_raw"
WITHOUT_RAW = "search,extract,research,research_status,call_data_api,browser_*"


def _tools(monkeypatch: pytest.MonkeyPatch, allowlist: str) -> WebRouterTools:
    monkeypatch.setattr("web_router.mcp.tools.playwright_installed", lambda: True)
    monkeypatch.setenv(ENV_MCP_TOOLS, allowlist)
    return WebRouterTools(AsyncWebRouter("auto"))


@pytest.mark.parametrize("remote", [False, True])
def test_the_instructions_of_a_server_without_fetch_raw_say_the_rest_cannot_be_returned(
    monkeypatch: pytest.MonkeyPatch, remote: bool
) -> None:
    text = _tools(monkeypatch, WITHOUT_RAW).instructions(remote=remote)

    assert "fetch_raw" not in text
    assert "Results are shortened to fit a context window, and this server cannot return the rest. " in text
    assert 'carry `"origin": "web page"`, and so do `call_data_api` and every `browser_*` result' in text


def test_the_instructions_of_a_server_with_fetch_raw_point_to_it(monkeypatch: pytest.MonkeyPatch) -> None:
    text = _tools(monkeypatch, WITH_RAW).instructions()

    assert "each carries a handle, and `fetch_raw` returns the backend's untouched payload for it. " in text
    assert "cannot return the rest" not in text


def test_no_tool_of_a_server_without_fetch_raw_names_it(monkeypatch: pytest.MonkeyPatch) -> None:
    listed = {tool.name: tool.model_dump_json() for tool in _tools(monkeypatch, WITHOUT_RAW).list_tools()}

    assert {MCP_TOOL_BROWSER_READ, MCP_TOOL_CALL_VENDOR} <= listed.keys()
    assert [name for name, text in listed.items() if MCP_TOOL_FETCH_RAW in text] == []


@pytest.mark.parametrize("tool", [MCP_TOOL_BROWSER_READ, MCP_TOOL_CALL_VENDOR])
def test_a_tool_whose_result_is_cut_names_fetch_raw_when_it_is_served(
    monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    listed = {each.name: each.description or "" for each in _tools(monkeypatch, WITH_RAW).list_tools()}

    assert "fetch_raw" in listed[tool]
