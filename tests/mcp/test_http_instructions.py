"""Over HTTP the model is told neither to call ``load_env`` nor to offer a visible local browser.

Each check has the stdio control beside it: with ``load_env`` turned on, the text offers it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.mcp.conftest import FAKE
from tests.mcp.http_helpers import initialize
from web_router.client import AsyncWebRouter
from web_router.constants import ENV_EXA_API_KEY
from web_router.constants_mcp_env import ENV_MCP_LOAD_ENV, MCP_LOAD_ENV_LOAD
from web_router.mcp.env_credentials import credential_variables
from web_router.mcp.http_transport import HttpSettings, build_app
from web_router.mcp.key_text import env_hint, key_hint, no_backend_hint, server_instructions
from web_router.mcp.server import build_server
from web_router.mcp.tools import WebRouterTools

LOAD_ENV = "load_env"
LOCAL_WINDOW = "visible window on their machine"


def _hints() -> list[str]:
    return [
        server_instructions(keyed=False),
        key_hint(),
        no_backend_hint(["TAVILY_API_KEY"]),
        env_hint("WEB_ROUTER_ENV_FILE", Path("/home/u/.config/web-router")),
    ]


def test_stdio_with_load_env_on_offers_it_and_a_local_window(
    stdio_switches: None, fake_provider: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_MCP_LOAD_ENV, MCP_LOAD_ENV_LOAD)
    text = WebRouterTools(AsyncWebRouter(FAKE)).instructions()

    assert LOAD_ENV in text
    assert LOCAL_WINDOW in text
    assert all(LOAD_ENV in hint for hint in _hints())


def test_with_load_env_off_no_hint_names_it(http_switches: None) -> None:
    assert not any(LOAD_ENV in hint for hint in _hints())
    assert "TAVILY_API_KEY" in no_backend_hint(["TAVILY_API_KEY"])


async def test_an_http_client_is_told_neither(http_switches: None, fake_provider: object) -> None:
    app = build_app(WebRouterTools(AsyncWebRouter(FAKE)), HttpSettings.resolve("127.0.0.1", 8000, None))

    [response] = await initialize(app, {})

    assert '"instructions"' in response.text
    assert LOAD_ENV not in response.text
    assert LOCAL_WINDOW not in response.text


def test_the_server_built_for_callers_sends_instructions_naming_no_server_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in credential_variables():  # only the one key set below, whatever the test machine holds
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(ENV_EXA_API_KEY, FAKE)
    tools = WebRouterTools(AsyncWebRouter(use_environment=False))

    sent = build_server(tools, remote=True).instructions or ""

    assert sent and not {name for name in credential_variables() if re.search(rf"\b{name}\b", sent)}
