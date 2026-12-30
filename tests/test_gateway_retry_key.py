"""``idempotency_key=``: sent to a Gateway as its own header, and refused where nothing would honour it."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from inspect import isawaitable
from typing import Any

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor
from web_router import AsyncWebRouter, ConfigurationError, GatewayError, InvalidParameterError, WebRouter

GATEWAY = {"gateway_url": "https://gateway.example.com", "api_key": "wr-gateway-key-0123456789"}
CALLS: dict[str, dict[str, Any]] = {
    "search": {"query": "q"},
    "extract": {"urls": "https://a.com"},
    "answer": {"query": "q"},
    "live_data": {"source": "books_pdp", "inputs": {"isbn": "9780140449136"}},
}
Run = Callable[..., Any]


@pytest.fixture(params=[WebRouter, AsyncWebRouter])
def run(request: pytest.FixtureRequest) -> Run:
    """One call on a fresh router built with ``setup``, sync and async."""

    def call(setup: dict[str, Any], method: str, **options: Any) -> Any:
        async def awaited() -> Any:
            result = getattr(request.param(**setup), method)(**options)
            return await result if isawaitable(result) else result

        return asyncio.run(awaited())

    return call


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """Every request made, each answered with a refusal."""
    seen: list[httpx.Request] = []

    def refuse(_: Any, request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(409, json={"error": {"code": "already_completed", "message": "done", "details": {}}})

    async def arefuse(_: Any, request: httpx.Request) -> httpx.Response:
        return refuse(_, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", arefuse)
    return seen


@pytest.mark.parametrize(
    ("run", "method"), [*((WebRouter, name) for name in CALLS), (AsyncWebRouter, "search")], indirect=["run"]
)
def test_the_key_is_sent_as_the_header_and_only_when_given(run: Run, sent: list[httpx.Request], method: str) -> None:
    for key in ({"idempotency_key": "order-7"}, {"idempotency_key": None}, {}):
        with pytest.raises(GatewayError, match="already_completed"):
            run(GATEWAY, method, **CALLS[method], vendor="nimble", **key)
    assert [request.headers.get_list("Idempotency-Key") for request in sent] == [["order-7"], [], []]
    assert sent[0].content == sent[2].content, "the key is not part of what the call asks for"


@pytest.mark.parametrize("key", ["", "planted\r\nX-Planted: 1"])
def test_a_key_no_header_can_carry_is_refused_unsent_and_unechoed(
    run: Run, sent: list[httpx.Request], key: Any
) -> None:
    with pytest.raises(InvalidParameterError, match="idempotency_key: must be a non-empty string") as refused:
        run(GATEWAY, "search", query="q", idempotency_key=key)
    assert sent == [] and "plant" not in str(refused.value)


@pytest.mark.parametrize("method", CALLS)
def test_a_direct_router_refuses_a_key_it_cannot_honour(run: Run, method: str) -> None:
    vendor = FakeVendor()
    with vendor.installed("vendor-a", methods=[*CALLS]):
        for key in ("order-7", ""):
            with pytest.raises(ConfigurationError, match="gateway_url="):
                run({}, method, **CALLS[method], vendor="vendor-a", idempotency_key=key)
        assert not vendor.ledger.calls
        run({}, method, **CALLS[method], vendor="vendor-a", idempotency_key=None)
    assert len(vendor.ledger.calls) == 1


def test_a_browser_takes_no_key(run: Run) -> None:
    with pytest.raises(TypeError, match="idempotency_key"):
        run(GATEWAY, "open_browser", vendor="local", idempotency_key="order-7")
