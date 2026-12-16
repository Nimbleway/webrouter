"""Opted-in basic Context search through public routers and loopback HTTP."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from tests.test_context_http import DESCRIPTION, KEY, _assert_safe, _config
from tests.test_context_http import context_http as context_http
from web_router import AsyncWebRouter, WebRouter
from web_router.exceptions import ProviderError


@pytest.fixture(scope="module")
def keyless_http() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            rich = payload["query"] == "keyless-rich"
            assert self.path == "/v1/web/search" and "Authorization" not in self.headers
            assert payload.get("highlightsOptions") == ({"enabled": True} if rich else None)
            body = (
                {"error": f"Rejected {KEY!r}"}
                if rich
                else {"results": [{"url": "https://example.com/source", "title": "Source", "description": DESCRIPTION}]}
            )
            encoded = json.dumps(body).encode()
            self.send_response(401 if rich else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_public_keyless_uses_basic_search_and_ignores_environment_when_disabled(
    keyless_http: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CONTEXT_DEV_API_KEY", KEY)
    with WebRouter(
        provider="context",
        use_environment=False,
        provider_config={"context": {"base_url": keyless_http, "allow_keyless": True}},
    ) as router:
        response = router.search("keyless", max_results=3)
    assert response.results[0].content == DESCRIPTION
    assert response.results[0].score is None
    assert response.cost_usd == 0 and response.cost_source == "keyless"


async def test_public_async_keyless_search(keyless_http: str) -> None:
    async with AsyncWebRouter(
        provider="context",
        use_environment=False,
        provider_config={"context": {"base_url": keyless_http, "allow_keyless": True}},
    ) as router:
        response = await router.search("keyless")
    assert response.results[0].content == DESCRIPTION
    assert response.cost_usd == 0 and response.cost_source == "keyless"


def test_keyless_opt_in_keeps_available_key_and_highlights(context_http: str) -> None:
    config = _config(context_http)
    config["context"]["allow_keyless"] = True
    with WebRouter(provider="context", provider_config=config) as router:
        response = router.search("keyed")
    assert response.results[0].content == "Relevant passage"
    assert response.cost_source != "keyless"


def test_keyless_rich_option_is_not_silently_dropped(keyless_http: str) -> None:
    with (
        WebRouter(
            provider="context",
            use_environment=False,
            provider_config={"context": {"base_url": keyless_http, "allow_keyless": True}},
        ) as router,
        pytest.raises(ProviderError) as caught,
    ):
        router.search("keyless-rich", provider_options={"highlightsOptions": {"enabled": True}})
    _assert_safe(caught.value)
    assert caught.value.status_code == 401


def test_keyless_opt_in_never_retries_a_failed_key_anonymously(context_http: str) -> None:
    config = _config(context_http)
    config["context"]["allow_keyless"] = True
    with WebRouter(provider="context", provider_config=config) as router, pytest.raises(ProviderError) as caught:
        router.search("status-401")
    _assert_safe(caught.value)
    assert caught.value.status_code == 401


@pytest.mark.parametrize("header", ["Authorization", b"Authorization", b"aUtHoRiZaTiOn"])
def test_custom_authorization_keeps_highlights(
    context_http: str, monkeypatch: pytest.MonkeyPatch, header: str | bytes
) -> None:
    monkeypatch.delenv("CONTEXT_DEV_API_KEY", raising=False)
    with WebRouter(
        provider="context",
        provider_config={
            "context": {
                "allow_keyless": True,
                "base_url": context_http,
                "headers": {header: f"Bearer {KEY}"},
            }
        },
    ) as router:
        response = router.search("keyed")
    assert response.results[0].content == "Relevant passage"
    assert response.cost_source != "keyless"


def test_cached_anonymous_cost_ignores_a_later_environment_key(
    keyless_http: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CONTEXT_DEV_API_KEY", raising=False)
    with WebRouter(
        provider="context", provider_config={"context": {"allow_keyless": True, "base_url": keyless_http}}
    ) as router:
        router.get_provider()
        monkeypatch.setenv("CONTEXT_DEV_API_KEY", KEY)
        response = router.search("keyless")
    assert response.cost_usd == 0 and response.cost_source == "keyless"
