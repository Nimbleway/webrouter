"""``solve_captchas`` through ``browser_open``, offline: which backend opens, what a cost cap refuses, and profiles."""

from __future__ import annotations

import json
from collections.abc import Iterator
from functools import partialmethod
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.conftest import FakeBrowserProvider
from tests.providers import local_browser_helpers
from tests.providers.captcha_extension_helpers import CAPSOLVER, KEY, extension, no_solver_environment
from tests.providers.local_browser_helpers import FakeProcess
from web_router import WebRouter
from web_router.constants import ENV_STEEL_API_KEY, MCP_TOOL_BROWSER_OPEN
from web_router.constants_mcp import MCP_TOOL_BUDGET_START
from web_router.constants_mcp_profiles import ENV_MCP_BROWSER_PROFILE_ALIASES
from web_router.exceptions import UnsupportedParameterError
from web_router.exceptions_typed import AllProvidersFailedError
from web_router.mcp.browser_profiles import configured_profiles
from web_router.mcp.server import call_tool, list_tools
from web_router.mcp.tools import WebRouterTools
from web_router.providers import _local_captcha
from web_router.providers.auto_browser import AutoBrowserProvider
from web_router.providers.local import LocalBrowserProvider
from web_router.providers.steel import SteelBrowserProvider
from web_router.registry import register_browser_provider, unregister_browser_provider
from web_router.types import BrowserRequest

__all__ = ["extension", "no_solver_environment"]

launch = local_browser_helpers.launch
saved_profiles = local_browser_helpers.saved_profiles

pytestmark = pytest.mark.usefixtures("no_solver_environment")


@pytest.fixture
def checked(monkeypatch: pytest.MonkeyPatch, extension: Path) -> list[Any]:
    """A key and an extension in the environment, and the solvers whose key would have been sent to CapSolver."""
    monkeypatch.setenv(CAPSOLVER.env_key, KEY)
    monkeypatch.setenv(CAPSOLVER.env_path, str(extension))
    sent: list[Any] = []
    monkeypatch.setattr(_local_captcha, "check_key", sent.append)
    return sent


@pytest.fixture
def cloud() -> Iterator[None]:
    class Cloud(FakeBrowserProvider):
        name = "cloud"

    register_browser_provider("cloud", Cloud)
    yield
    unregister_browser_provider("cloud")


class _LocalReached(Exception):
    """``local`` was asked to open. No chain recovers from it, so a test cannot miss it."""


@pytest.fixture
def refusing_cloud(no_keys: None, checked: list[Any], monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """The default chain with one cloud key set, whose vendor answers 402; returns the requests it got."""
    asked: list[httpx.Request] = []

    def refuse(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(402, json={"message": "out of credit"})

    def reached(*_: Any, **__: Any) -> None:
        raise _LocalReached

    monkeypatch.setenv(ENV_STEEL_API_KEY, "steel-test-key")
    monkeypatch.setenv(CAPSOLVER.env_key, KEY)
    transport = httpx.MockTransport(refuse)
    monkeypatch.setattr(
        SteelBrowserProvider, "__init__", partialmethod(SteelBrowserProvider.__init__, transport=transport)
    )
    monkeypatch.setattr(LocalBrowserProvider, "open", reached)
    monkeypatch.setattr(LocalBrowserProvider, "aopen", reached)
    return asked


async def _open(tools: WebRouterTools, **arguments: Any) -> str:
    """The error ``browser_open`` answers with."""
    result = await call_tool(tools, MCP_TOOL_BROWSER_OPEN, arguments)
    assert result.is_error
    return result.content[0].model_dump_json()


@pytest.mark.usefixtures("cloud", "launch")
@pytest.mark.parametrize("options", [{}, {"solve_captchas": True}])
def test_auto_opens_a_configured_cloud_backend_before_local(options: dict[str, Any], checked: list[Any]) -> None:
    with AutoBrowserProvider(chain=["cloud", "local"]).open(BrowserRequest(**options)) as browser:
        assert browser.provider == "cloud"
    assert checked == [] and FakeProcess.instances == []


def test_a_cloud_refusal_never_falls_through_to_a_local_solve(refusing_cloud: list[httpx.Request]) -> None:
    router = WebRouter()
    with pytest.raises(AllProvidersFailedError) as refused:
        router.open_browser(solve_captchas=True)
    assert len(refusing_cloud) == 1
    assert "steel" in str(refused.value) and CAPSOLVER.env_key not in str(refused.value)
    assert KEY not in str(refused.value)
    with pytest.raises(_LocalReached):  # The same refusal does reach ``local`` without the option.
        router.open_browser()
    with pytest.raises(_LocalReached):  # And naming ``local`` selects it.
        WebRouter("local").open_browser(solve_captchas=True)


async def test_a_cloud_refusal_never_falls_through_to_a_local_solve_over_mcp(
    refusing_cloud: list[httpx.Request],
) -> None:
    tools = WebRouterTools()
    try:
        refusal = await _open(tools, solve_captchas=True)
    finally:
        await tools.aclose()
    assert len(refusing_cloud) == 1
    assert "steel" in refusal and "_LocalReached" not in refusal and CAPSOLVER.env_key not in refusal
    assert KEY not in refusal


@pytest.mark.usefixtures("launch")
@pytest.mark.parametrize("options", [{"stealth": "low"}, {"proxy_country": "us"}])
def test_auto_fails_when_no_backend_can_serve_the_option(options: dict[str, Any]) -> None:
    with pytest.raises(UnsupportedParameterError):
        AutoBrowserProvider(chain=["local"]).open(BrowserRequest(**options))
    assert FakeProcess.instances == []


@pytest.mark.usefixtures("launch")
async def test_a_cost_cap_refuses_a_local_solve_before_the_key_is_sent(checked: list[Any]) -> None:
    tools = WebRouterTools()
    try:
        started = await call_tool(tools, MCP_TOOL_BUDGET_START, {"max_cost_usd": 1.0, "time_limit_s": 60})
        assert not started.is_error
        assert "budget" in (await _open(tools, provider="local", solve_captchas=True)).lower()
    finally:
        await tools.aclose()
    assert checked == [] and FakeProcess.instances == []


async def test_a_saved_profile_alias_refuses_a_solve(
    launch: Any, saved_profiles: Path, checked: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_MCP_BROWSER_PROFILE_ALIASES, json.dumps({"pilot": "private-profile"}))
    tools = WebRouterTools(browser_profiles=configured_profiles())
    try:
        refusal = await _open(tools, profile_alias="pilot", solve_captchas=True)
    finally:
        await tools.aclose()
    assert "does not work with a saved profile" in refusal and "profile_alias" in refusal
    assert checked == [] and FakeProcess.instances == []
    assert not (saved_profiles / "private-profile").exists()


def test_the_description_asks_for_consent_and_states_the_bill() -> None:
    opener = next(tool for tool in list_tools(WebRouterTools()).tools if tool.name == MCP_TOOL_BROWSER_OPEN)
    assert opener.description is not None
    for said in ("opens first if `provider` is unset", "explicit consent", "third-party extension", "CapSolver"):
        assert said in opener.description
