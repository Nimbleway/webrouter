"""The operator's extra browser origins: an extension may reach a tokenless loopback server, a web page may not."""

from __future__ import annotations

import httpx
import pytest

from tests.mcp.http_helpers import ACCEPT, INITIALIZE, initialize
from web_router.constants_mcp_http import ENV_MCP_ALLOWED_ORIGINS, ENV_MCP_TOKEN, MCP_HTTP_PATH
from web_router.exceptions import ConfigurationError
from web_router.mcp.http_origins import parse_origins
from web_router.mcp.http_transport import HttpSettings, build_app
from web_router.mcp.tools import WebRouterTools

CHROME = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
FIREFOX = "moz-extension://0b8e7d0a-5f0e-4b8b-9f4a-1c2d3e4f5a6b"
TOKEN = "s3cret-token"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, ()),
        ("", ()),
        (" , ", ()),
        (f" {CHROME.upper()}/ ,", (CHROME,)),
        ("chrome-extension://*, moz-extension://*", ("chrome-extension://*", "moz-extension://*")),
        ("https://app.example:8443", ("https://app.example:8443",)),
    ],
)
def test_origins_are_read_comma_separated_and_normalized(value: str | None, expected: tuple[str, ...]) -> None:
    assert parse_origins(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "*",
        "https://*",
        "http://*.example.com",
        "chrome-extension://*.x",
        "chrome-extension",
        "app.example",
        "https://app.example/path",
        "https://app.example?q=1",
        "https://app.example#top",
        "https://user@app.example",
        "https://",
        "http://[::1",
        "https://app.example:99999",
        f"{CHROME}, *",
    ],
)
def test_anything_but_an_origin_or_an_extension_wildcard_is_refused(value: str) -> None:
    with pytest.raises(ConfigurationError, match=ENV_MCP_ALLOWED_ORIGINS):
        parse_origins(value)


def test_extra_origins_do_not_replace_the_token_off_loopback() -> None:
    with pytest.raises(ConfigurationError, match=ENV_MCP_TOKEN):
        HttpSettings.resolve("0.0.0.0", 8000, None, CHROME)


async def test_by_default_an_extension_is_turned_away(tools: WebRouterTools) -> None:
    app = build_app(tools, HttpSettings.resolve("127.0.0.1", 8000, None))

    [response] = await initialize(app, {"Origin": CHROME})

    assert response.status_code == 403


@pytest.mark.parametrize("allowed", [CHROME, "chrome-extension://*", f"https://app.example, {CHROME.upper()}"])
async def test_an_allowed_extension_opens_a_session_and_gets_cors_headers(tools: WebRouterTools, allowed: str) -> None:
    app = build_app(tools, HttpSettings.resolve("127.0.0.1", 8000, None, allowed))

    [response] = await initialize(app, {"Origin": CHROME})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == CHROME
    assert "mcp-session-id" in response.headers["access-control-expose-headers"]


@pytest.mark.parametrize(
    "origin",
    [FIREFOX, "https://attacker.example", "http://chrome-extension.attacker.example", f"{CHROME}/path"],
)
async def test_other_origins_are_still_turned_away(tools: WebRouterTools, origin: str) -> None:
    app = build_app(tools, HttpSettings.resolve("127.0.0.1", 8000, None, "chrome-extension://*"))

    [response] = await initialize(app, {"Origin": origin})

    assert response.status_code == 403
    assert "access-control-allow-origin" not in response.headers


async def test_an_allowed_origin_does_not_lift_the_host_check(tools: WebRouterTools) -> None:
    """DNS rebinding sends a foreign ``Host``; the extra origins answer ``Origin`` only."""
    app = build_app(tools, HttpSettings.resolve("127.0.0.1", 8000, None, CHROME))

    [response] = await initialize(app, {"Origin": CHROME, "Host": "attacker.example:8000"})

    assert response.status_code == 421


async def test_with_a_token_the_preflight_is_answered_and_the_request_still_needs_it(tools: WebRouterTools) -> None:
    app = build_app(tools, HttpSettings.resolve("0.0.0.0", 8000, TOKEN, FIREFOX))
    preflight = {
        "Origin": FIREFOX,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization",
    }

    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        answered = await client.options(MCP_HTTP_PATH, headers=preflight)
    with_token, without = await initialize(
        app, {"Origin": FIREFOX, "Authorization": f"Bearer {TOKEN}"}, {"Origin": FIREFOX}
    )

    assert answered.status_code == 200
    assert answered.headers["access-control-allow-origin"] == FIREFOX
    assert with_token.status_code == 200
    assert without.status_code == 401


@pytest.mark.parametrize(
    "value",
    [
        "https://alice:hunter2@app.example",
        "chrome-extension://*, https://bob:pw@x.example",
        "https://alice:hunter2\uff20app.example",  # a fullwidth at sign, which urlsplit refuses
    ],
)
def test_a_refused_entry_with_a_password_is_not_echoed(value: str) -> None:
    with pytest.raises(ConfigurationError, match=ENV_MCP_ALLOWED_ORIGINS) as refused:
        parse_origins(value)

    assert "hunter2" not in str(refused.value)
    assert "pw@" not in str(refused.value)


async def test_the_first_origin_is_the_one_judged(tools: WebRouterTools) -> None:
    """With two ``Origin`` headers the SDK reads the first, so the allow-list must judge that one too."""
    app = build_app(tools, HttpSettings.resolve("127.0.0.1", 8000, None, CHROME))
    served = app
    while not hasattr(served, "router"):
        served = served.app  # type: ignore[attr-defined]
    headers = [*ACCEPT.items(), ("Origin", "https://attacker.example"), ("Origin", CHROME)]

    async with served.router.lifespan_context(served):  # type: ignore[attr-defined]
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            response = await client.post(MCP_HTTP_PATH, headers=headers, json=INITIALIZE)

    assert response.status_code == 403
