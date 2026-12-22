"""The keys a caller's router was given in code are masked out of a failure's text, wherever the config holds them."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.vendors.conftest import Recorder
from web_router.client import AsyncWebRouter
from web_router.constants_mcp_env import ENV_MCP_PROFILE, MCP_PROFILE_FULL
from web_router.constants_vendors_mcp import MCP_TOOL_CALL_VENDOR
from web_router.mcp.identity import Principal
from web_router.mcp.masking import CREDENTIAL_SETTINGS, mask_configured_text, masking_too
from web_router.mcp.redaction import secret_field
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools

KEY = "caller-fake-key-0001"
"""A synthetic credential, with no vendor's prefix."""

SHAPES: dict[str, dict[str, Any]] = {
    "chain_pair": {"auto": {"chain": [("exa", {"api_key": KEY})]}},
    "list_under_a_key": {"custom": {"api_keys": [KEY, "caller-fake-key-0002"]}},
    "nested_block_under_a_key": {"custom": {"credentials": {"primary": KEY}}},
    "credential_setting": {"oxylabs": {"username": KEY, "api_key": "caller-fake-key-0002"}},
}


@pytest.mark.parametrize("config", SHAPES.values(), ids=SHAPES.keys())
def test_a_key_echoed_in_a_backend_error_is_masked_whatever_shape_held_it(config: dict[str, Any]) -> None:
    with masking_too(config):
        assert KEY not in mask_configured_text(f"401 invalid key {KEY}")
    assert KEY in mask_configured_text(f"401 invalid key {KEY}")  # only for the call that held it


def test_a_setting_beside_the_key_and_a_blank_key_are_left_alone() -> None:
    with masking_too({"auto": {"members_config": {"datadog": {"api_key": " ", "site": "us5"}}}}):
        assert mask_configured_text("site us5") == "site us5"


def test_every_provider_setting_read_from_a_credential_variable_is_masked() -> None:
    providers = Path(__file__).parents[2] / "src" / "web_router" / "providers"
    settings = {name for path in providers.rglob("*.py") for name in re.findall(r'setting="(\w+)"', path.read_text())}
    assert settings and {name for name in settings if not secret_field(name)} <= CREDENTIAL_SETTINGS


@pytest.mark.parametrize("server_holds", [False, True], ids=["server_holds_none", "server_holds_its_own"])
async def test_a_callers_data_api_login_echoed_by_the_vendor_is_masked(
    http_switches: None, monkeypatch: pytest.MonkeyPatch, server_holds: bool
) -> None:
    """Zefix signs in with a user name and password, neither named like a key: both are masked all the same."""
    monkeypatch.setenv(ENV_MCP_PROFILE, MCP_PROFILE_FULL)
    if server_holds:
        monkeypatch.setenv("ZEFIX_USERNAME", "server-fake-user-0003")
        monkeypatch.setenv("ZEFIX_PASSWORD", "server-fake-pass-0004")
    login = {"username": "caller-fake-user-0001", "password": "caller-fake-pass-0002"}
    router = AsyncWebRouter(data_api_credentials={"zefix": login}, use_environment=False)
    recorder = Recorder(lambda request: httpx.Response(401, text=f"bad login {login} for {request.headers}"))
    router._caller()._async_transport = httpx.MockTransport(recorder)
    caller = Principal("data-api", frozenset({MCP_TOOL_CALL_VENDOR}))

    arguments = {"endpoint": "zefix.companies.search", "params": {"name": "Swisscom"}}
    result = await call_tool(WebRouterTools(router), MCP_TOOL_CALL_VENDOR, arguments, caller)

    text = str(result.content)
    assert len(recorder.requests) == 1 and "bad login" in text
    assert not any(value in text for value in (*login.values(), "server-fake-user-0003", "server-fake-pass-0004"))
