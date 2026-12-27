"""Saved Chromium profiles are an operator opt-in on local stdio."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests.providers import local_browser_helpers
from tests.providers.local_browser_helpers import FakeProcess
from web_router.constants import MCP_TOOL_BROWSER_CLOSE, MCP_TOOL_BROWSER_OPEN
from web_router.constants_mcp_profiles import ENV_MCP_BROWSER_PROFILE_ALIASES
from web_router.exceptions import ConfigurationError
from web_router.mcp.browser_profiles import configured_profiles
from web_router.mcp.server import build_server, call_tool, list_tools
from web_router.mcp.tools import WebRouterTools

launch = local_browser_helpers.launch
saved_profiles = local_browser_helpers.saved_profiles


@pytest.fixture
def profiles(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setenv("WEB_ROUTER_MCP_TOOLS", "browser_*")
    mapping = {"pilot": "private-profile"}
    monkeypatch.setenv(ENV_MCP_BROWSER_PROFILE_ALIASES, json.dumps(mapping))
    return mapping


def _properties(tools: WebRouterTools) -> dict[str, Any]:
    browser_open = next(tool for tool in list_tools(tools).tools if tool.name == MCP_TOOL_BROWSER_OPEN)
    return browser_open.input_schema["properties"]


async def test_only_the_alias_is_public_and_it_opens_local_chromium(
    profiles: dict[str, str], launch: Any, saved_profiles: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "profile_alias" not in _properties(WebRouterTools())
    tools = WebRouterTools(browser_profiles=configured_profiles())
    monkeypatch.setenv(ENV_MCP_BROWSER_PROFILE_ALIASES, '{"changed":"different"}')
    try:
        properties = _properties(tools)
        assert properties["profile_alias"]["enum"] == ["pilot"]
        assert {"profile", "persist_profile", "provider_options", "cdp_url"}.isdisjoint(properties)
        opened = await call_tool(tools, MCP_TOOL_BROWSER_OPEN, {"profile_alias": "pilot"})
        assert not opened.is_error
        result = opened.structured_content
        assert result is not None and result["provider"] == "local"
        assert set(result) == {"session_id", "provider", "vendor", "state", "note"}
        text = opened.content[0].model_dump_json()
        assert all(value not in text for value in ("private-profile", str(saved_profiles), "ws://", "devtools"))
        profile = saved_profiles / "private-profile"
        assert (profile / "profile").is_dir()
        locked = await call_tool(tools, MCP_TOOL_BROWSER_OPEN, {"profile_alias": "pilot"})
        assert locked.is_error and "already in use" in locked.content[0].model_dump_json()
        assert await tools.call(MCP_TOOL_BROWSER_CLOSE, {"session_id": result["session_id"]}) == {
            "session_id": result["session_id"],
            "state": "released",
        }
        assert not (profile / ".in-use").exists()
    finally:
        await tools.aclose()


@pytest.mark.parametrize(
    "args",
    [
        {"profile_alias": "../not-allowed"},
        {"profile_alias": "not-allowed"},
        {"profile_alias": ["pilot"]},
        {"profile_alias": None},
        {"profile_alias": "pilot", "provider": "auto"},
        {"profile_alias": "pilot", "vendor": "auto"},
        {"profile_alias": "pilot", "profile": "not-allowed"},
        {"profile_alias": "pilot", "cdp_url": "ws://not-allowed"},
    ],
)
async def test_mcp_rejects_unapproved_browser_identity_inputs(
    profiles: dict[str, str], launch: Any, saved_profiles: Path, args: dict[str, Any]
) -> None:
    tools = WebRouterTools(browser_profiles=configured_profiles())
    try:
        result = await call_tool(tools, MCP_TOOL_BROWSER_OPEN, args)
        assert result.is_error
        assert "not-allowed" not in result.content[0].model_dump_json()
        assert not FakeProcess.instances
    finally:
        await tools.aclose()


def test_http_cannot_serve_tools_with_aliases(profiles: dict[str, str]) -> None:
    with pytest.raises(ConfigurationError, match="only available over local stdio"):
        build_server(WebRouterTools(browser_profiles=profiles), remote=True)


@pytest.mark.parametrize(
    "config",
    ["", "[]", '{"pilot":null}', '{"pilot":"/tmp/secret"}', '{"bad/name":"valid"}', '{"pilot":"a","pilot":"b"}'],
)
def test_invalid_server_configuration_fails_without_echoing_it(config: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_BROWSER_PROFILE_ALIASES, config)
    with pytest.raises(ConfigurationError, match="mapping unique aliases") as error:
        configured_profiles()
    assert "/tmp/secret" not in str(error.value)
