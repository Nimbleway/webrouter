"""The capabilities report a caller with keys of their own reads: what their own ``provider_config`` unlocks."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from web_router.client import AsyncWebRouter
from web_router.constants import (
    ENV_BROWSERBASE_API_KEY,
    ENV_EXA_API_KEY,
    ENV_NIMBLE_API_KEY,
    ENV_PERPLEXITY_API_KEY,
    MCP_RESOURCE_URI,
    MCP_TOOL_EXTRACT,
    MCP_TOOL_SEARCH,
    PROVIDER_AUTO,
    PROVIDER_BRIGHTDATA,
    PROVIDER_NIMBLE,
    PROVIDER_OXYLABS,
)
from web_router.constants_live_data import MCP_METHOD_LIVE_DATA
from web_router.mcp.env_credentials import credential_variables
from web_router.mcp.methods import EACH_METHOD
from web_router.mcp.resources import read_resource
from web_router.mcp.tools import WebRouterTools

OWN_KEYS = {
    "exa": ENV_EXA_API_KEY,  # search, extract and answer
    "perplexity": ENV_PERPLEXITY_API_KEY,  # search, answer and research
    "nimble": ENV_NIMBLE_API_KEY,  # every method but browse, live data included
    "browserbase": ENV_BROWSERBASE_API_KEY,  # extract, browse and a browser
}
"""Backends the caller holds a key for, and the variable that would hold the same key on the server."""


@pytest.fixture(autouse=True)
def no_server_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in credential_variables():
        monkeypatch.delenv(name, raising=False)


def _report(config: dict[str, Any]) -> dict[str, Any]:
    tools = WebRouterTools(AsyncWebRouter(provider_config=config, use_environment=False))
    return dict(json.loads(read_resource(tools, MCP_RESOURCE_URI).contents[0].text))


def test_a_callers_report_lists_what_their_own_keys_unlock_as_the_same_keys_on_the_server_would(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    own = _report({name: {"api_key": f"test-own-key-{name}"} for name in OWN_KEYS})
    for variable in OWN_KEYS.values():
        monkeypatch.setenv(variable, "test-server-key")
    server = WebRouterTools(AsyncWebRouter()).capabilities()

    assert {method.key: own[method.key] for method in EACH_METHOD} == {
        method.key: server[method.key] for method in EACH_METHOD
    }


@pytest.mark.parametrize(
    "config",
    [{PROVIDER_AUTO: {"api_key": "k"}}, {PROVIDER_AUTO: {"members_config": {"exa": {"api_key": "k"}}}}],
    ids=["auto_key", "members_config"],
)
def test_a_key_auto_alone_holds_unlocks_nothing_a_caller_could_name(config: dict[str, Any]) -> None:
    report, keyless = _report(config), _report({})

    assert {method.key: report[method.key] for method in EACH_METHOD} == {
        method.key: keyless[method.key] for method in EACH_METHOD
    }


@pytest.mark.parametrize(
    ("name", "config", "method", "listed"),
    [
        (PROVIDER_OXYLABS, {"api_key": "k"}, MCP_METHOD_LIVE_DATA, False),
        (PROVIDER_BRIGHTDATA, {"api_key": "k"}, MCP_TOOL_EXTRACT, False),
        (PROVIDER_BRIGHTDATA, {"api_key": "k", "zone": "z"}, MCP_TOOL_EXTRACT, True),
        ("exa-litellm", {"base_url": "https://proxy.test"}, MCP_TOOL_SEARCH, False),
        ("exa-litellm", {"api_key": "k"}, MCP_TOOL_SEARCH, False),
        ("merchant", {"agent_profile_url": "https://shop.test/agent.json"}, MCP_METHOD_LIVE_DATA, True),
        ("tavily", {"api_key": "k", "base_url": "https://proxy.test"}, MCP_TOOL_SEARCH, False),
    ],
    ids=[
        "oxylabs_without_username",
        "brightdata_without_zone",
        "brightdata_with_zone",
        "litellm_without_key",
        "litellm_without_url",
        "merchant_profile",
        "an_entry_its_backend_refuses",
    ],
)
def test_a_backend_is_listed_only_when_a_named_call_could_build_it(
    name: str, config: dict[str, Any], method: str, listed: bool
) -> None:
    assert (name in _report({name: config})[method]) == listed


async def test_nimble_given_its_async_client_is_listed_for_live_data() -> None:
    async with httpx.AsyncClient() as client:
        assert PROVIDER_NIMBLE in _report({PROVIDER_NIMBLE: {"async_client": client}})[MCP_METHOD_LIVE_DATA]
