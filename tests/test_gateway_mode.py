"""``WebRouter(gateway_url=..., api_key=...)``: what it sends, what it refuses, and that nothing else runs here."""

from __future__ import annotations

import asyncio
import json
import pickle
from collections.abc import Callable
from inspect import isawaitable, signature
from typing import Any

import httpx
import pytest

from tests.providers import local_browser_helpers
from web_router import AsyncWebRouter, LiveDataSource, Provider, WebRouter, client_names
from web_router.constants_gateway import GATEWAY_ACCEPTS, GATEWAY_MODE_NAMES
from web_router.exceptions import ConfigurationError

GATEWAY = {"gateway_url": "https://gateway.example.com", "api_key": "wr-gateway-key-0123456789"}
launch = local_browser_helpers.launch
ROUTERS = (WebRouter, AsyncWebRouter)
SOURCE = LiveDataSource(name="pdp", provider="nimble")
PDP = {"source": "pdp", "provider": "nimble"}
ANSWERS: dict[str, dict[str, Any]] = {
    "search": {"provider": "exa", "query": "q", "results": []},
    "extract": {"provider": "exa", "documents": [{"url": "https://a.com", "content": "A"}]},
    "answer": {"provider": "exa", "query": "q", "answer": "A"},
    "live_data": {"provider": "nimble", "source": "pdp", "records": []},
}

REFUSED_NAMES = """benchmark benchmark_extract browse budget cache call_data_api call_vendor data_api data_api_endpoint
    data_api_request data_apis estimate evaluate find_data_api_endpoints find_vendor_endpoints get_answer_provider
    get_browse_provider get_browser_provider get_extract_provider get_live_data_provider get_provider
    get_research_provider get_template_provider github_read keeping_vendor_credentials_of live_data_source
    live_data_sources log_spend plan reattach_browse reattach_research research run run_template submit_browse
    submit_research template templates vendor vendor_credential_source vendor_endpoint vendor_request vendors
    warmup"""
OPTIONS = {"provider_options", "vendor_options"}
REFUSED_ARGUMENTS = {
    "search": {*OPTIONS, "optimize_for", "budget", "data_apis", "data_apis_only", "configured_only", "max_age"},
    "extract": {*OPTIONS, "optimize_for", "profile", "budget", "data_apis", "configured_only", "max_age"},
    "answer": {*OPTIONS, "optimize_for", "budget", "max_age"},
    "live_data": OPTIONS,
    "open_browser": {"solve_captchas"},
}
REFUSED_OPTIONS: dict[str, Any] = {
    "provider_config": {"exa": {"api_key": "k"}},
    "router": "data-driven",
    "router_config": {},
    "route_tools": ["search"],
    "route_modes": False,
    "fail_on_router_error": True,
    "url_policy": "public_only",
    "data_api_credentials": {},
    "vendor_credentials": {},
    "max_concurrency": 2,
    "hop_timeout": 1.0,
    "timeout_cooldown": False,
    "use_environment": False,
    "cache": "memory",
}


@pytest.fixture(params=ROUTERS)
def run(request: pytest.FixtureRequest) -> Callable[..., Any]:
    """Call one method of a fresh router in Gateway mode, on the sync and the async one."""

    def call(method: str, *args: Any, **options: Any) -> Any:
        router = request.param(**GATEWAY)

        async def awaited() -> Any:
            result = getattr(router, method)(*args, **options)
            return await result if isawaitable(result) else result

        return asyncio.run(awaited())

    return call


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any], float]]:
    """The method, body and time limit of each request, answered as a Gateway would."""
    seen: list[tuple[str, dict[str, Any], float]] = []

    def reply(_: Any, request: httpx.Request) -> httpx.Response:
        method = request.url.path.removeprefix("/v1/")
        seen.append((method, json.loads(request.content), request.extensions["timeout"]["read"]))
        return httpx.Response(200, json=ANSWERS[method])

    async def areply(_: Any, request: httpx.Request) -> httpx.Response:
        return reply(_, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reply)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", areply)
    return seen


@pytest.mark.parametrize(
    ("method", "args", "options", "body"),
    [
        (
            "search",
            ("q",),
            {"max_results": 3, "data_apis": False, "data_apis_only": False, "budget": None, "timeout": 7},
            {"query": "q", "max_results": 3},
        ),
        ("answer", ("q",), {"provider": "EXA", "timeout": 7}, {"query": "q", "provider": "exa"}),
        ("live_data", (SOURCE, {"id": 1}), {}, {**PDP, "inputs": {"id": 1}}),
        ("live_data", ("pdp",), {"provider": Provider.NIMBLE, "format": "markdown"}, {**PDP, "format": "markdown"}),
    ],
)
def test_a_call_becomes_one_request(
    run: Callable[..., Any], sent: list[Any], method: str, args: Any, options: Any, body: dict[str, Any]
) -> None:
    assert run(method, *args, **options).provider == ANSWERS[method]["provider"]
    assert sent == [(method, {"provider": "auto", **body}, options.get("timeout", 600))]


def test_a_url_no_backend_could_fetch_is_a_failure_and_not_sent(run: Callable[..., Any], sent: list[Any]) -> None:
    response = run("extract", ["https://a.com", "ftp://b.com"], format="html", timeout=7)
    assert [failure.url for failure in response.failures] == ["ftp://b.com"]
    assert sent == [("extract", {"provider": "auto", "urls": ["https://a.com"], "format": "html"}, 7)]


@pytest.mark.parametrize(
    ("method", "args", "options"),
    [
        ("search", ("q",), {"max_age": 0}),
        ("search", ("q",), {"budget": False}),
        ("search", ("q",), {"data_apis_only": 0}),
        ("search", ("q",), {"data_apis": True}),
        ("search", ("q",), {"provider": object()}),
        ("live_data", ("pdp",), {}),
        ("live_data", (SOURCE,), {"provider": "apify"}),
        ("open_browser", ("steel",), {}),
        ("open_browser", ("local",), {"solve_captchas": True}),
    ],
)
def test_what_a_gateway_cannot_honour_is_refused_unsent(
    run: Callable[..., Any], sent: list[Any], method: str, args: Any, options: Any
) -> None:
    with pytest.raises(ConfigurationError):
        run(method, *args, **options)
    assert sent == []


@pytest.mark.parametrize("router", ROUTERS)
def test_every_public_name_and_argument_is_decided(router: type) -> None:
    """A new method or argument fails here until it is listed: in ``GATEWAY_ACCEPTS``, or above as refused."""
    names = {name for name in dir(router) if not name.startswith("_")} - {"submit_planned"}
    assert names - GATEWAY_MODE_NAMES == set(REFUSED_NAMES.split())
    gateway = router(**GATEWAY)
    for name in names - GATEWAY_MODE_NAMES:
        with pytest.raises(ConfigurationError, match=f"does not support {name};"):
            getattr(gateway, name)
        assert not hasattr(gateway, name)
    for method, accepted in GATEWAY_ACCEPTS.items():
        taken = signature(getattr(router, method)).parameters
        names = vars(client_names)[taken["names"].annotation.split("[")[1]]  # Unpack[CallNames[...]], or VendorNames
        assert {*taken, *names.__annotations__} - {"self", "names"} - accepted == REFUSED_ARGUMENTS[method]


@pytest.mark.parametrize("router", ROUTERS)
def test_every_other_constructor_option_is_refused(router: type) -> None:
    assert set(signature(router).parameters) == {*REFUSED_OPTIONS, "provider", *GATEWAY}
    for name, value in REFUSED_OPTIONS.items():
        with pytest.raises(ConfigurationError, match="does not support"):
            router(**GATEWAY, **{name: value})


@pytest.mark.parametrize("router", ROUTERS)
def test_the_url_and_the_key_go_together(router: type) -> None:
    for name, value in GATEWAY.items():
        with pytest.raises(ConfigurationError, match="go together"):
            router(**{name: value})


def test_a_subclass_is_refused() -> None:
    with pytest.raises(ConfigurationError, match="Mine"):
        type("Mine", (WebRouter,), {})(**GATEWAY)


def test_printing_or_pickling_a_router_shows_no_key() -> None:
    gateway = WebRouter(**GATEWAY)
    with pytest.raises(TypeError) as unpicklable:  # as for a direct router
        pickle.dumps(gateway)
    assert GATEWAY["api_key"] not in f"{gateway!r}{unpicklable.value}"


@pytest.mark.parametrize("router", ROUTERS)
async def test_a_local_browser_opens_and_closes_with_the_router(router: type, launch: Any, sent: list[Any]) -> None:
    gateway = router("open_browser:local", **GATEWAY)
    opened = [gateway.open_browser(), gateway.open_browser(vendor="local", headless=False)]
    browsers = [await handle if isawaitable(handle) else handle for handle in opened]
    assert all(browser.cdp_url.startswith("ws://127.0.0.1:") for browser in browsers)
    gateway.close() if router is WebRouter else await gateway.aclose()
    assert gateway._transport._client.is_closed
    assert [process.poll() is None for process in local_browser_helpers.FakeProcess.instances] == [False, False]
    assert sent == []
