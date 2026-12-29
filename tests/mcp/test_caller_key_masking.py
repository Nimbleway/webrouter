"""The keys a caller's router was given in code are masked out of a failure's text, wherever the config holds them."""

from __future__ import annotations

import base64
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


@pytest.mark.parametrize(
    ("data_api", "shown"),
    [
        ({"apple-ads": {"org_id": "4242", "client_secret": KEY}}, "4242"),  # the catalog marks org_id no secret
        ({"datadog": {"api_key": KEY, "site": "us5"}}, "us5"),  # a vendor setting, read from the same mapping
        ({"no-such-vendor": {"org_id": KEY}}, None),  # a vendor the catalog lacks: every value is masked
        ({"datadog": "not-a-mapping", "zefix": {"password": KEY}}, None),  # a malformed entry breaks no call
    ],
    ids=["catalog_credential_shown", "vendor_setting_shown", "unknown_vendor_masked", "malformed_entry_skipped"],
)
def test_a_callers_data_api_credentials_are_masked_as_the_catalog_marks_them(data_api: Any, shown: str | None) -> None:
    with masking_too({}, data_api):
        assert KEY not in mask_configured_text(f"401 for {KEY}")
        assert shown is None or mask_configured_text(f"at {shown}") == f"at {shown}"


def test_every_provider_setting_read_from_a_credential_variable_is_masked() -> None:
    providers = Path(__file__).parents[2] / "src" / "web_router" / "providers"
    settings = {name for path in providers.rglob("*.py") for name in re.findall(r'setting="(\w+)"', path.read_text())}
    assert settings and {name for name in settings if not secret_field(name)} <= CREDENTIAL_SETTINGS


async def test_a_callers_data_api_login_echoed_by_the_vendor_never_reaches_the_model(
    http_switches: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End to end through the MCP tool: Zefix signs in with a user name and password, neither named like a key, and an
    echoed ``Basic`` header carries both base64-encoded."""
    monkeypatch.setenv(ENV_MCP_PROFILE, MCP_PROFILE_FULL)
    login = {"username": "caller-fake-user-0001", "password": "caller-fake-pass-0002"}
    router = AsyncWebRouter(data_api_credentials={"zefix": login}, use_environment=False)
    recorder = Recorder(
        lambda request: httpx.Response(401, text=f"bad login {login} {request.headers['authorization']}")
    )
    router._caller()._async_transport = httpx.MockTransport(recorder)
    caller = Principal("data-api", frozenset({MCP_TOOL_CALL_VENDOR}))

    arguments = {"endpoint": "zefix.companies.search", "params": {"name": "Swisscom"}}
    result = await call_tool(WebRouterTools(router), MCP_TOOL_CALL_VENDOR, arguments, caller)

    encoded = base64.b64encode(b"caller-fake-user-0001:caller-fake-pass-0002").decode()
    assert [request.headers["authorization"] for request in recorder.requests] == [f"Basic {encoded}"]
    text = str(result.content)
    assert "bad login" in text and not any(value in text for value in (*login.values(), encoded[:20]))
