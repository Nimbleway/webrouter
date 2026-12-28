"""The library's own Gateway mode calling the real REST app in process, so a rename on one side alone fails here."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.api.conftest import Rig
from web_router import AsyncWebRouter, GatewayProviderError


@pytest.fixture
async def router(rig: Rig, held_pool: Any, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncWebRouter]:
    """A router whose requests reach an app that holds a key for ``vendor-a`` alone."""
    gateway = httpx.ASGITransport(app=rig.app(pool=held_pool))
    monkeypatch.setattr(
        httpx.AsyncHTTPTransport, "handle_async_request", lambda _, sent: gateway.handle_async_request(sent)
    )
    async with AsyncWebRouter(gateway_url="http://127.0.0.1", api_key=rig.token) as built:
        yield built


@pytest.mark.parametrize(
    ("method", "options", "payload"),
    [
        ("search", {"query": "q", "max_results": 3}, ["results"]),
        ("extract", {"urls": "https://docs.example/page"}, ["documents"]),
        ("answer", {"query": "q"}, ["answer", "citations"]),
        ("live_data", {"source": "books_pdp", "inputs": {"isbn": "9780140449136"}}, ["data", "records"]),
    ],
)
async def test_each_method_is_served_and_read(
    router: AsyncWebRouter, vendor: FakeVendor, method: str, options: dict[str, Any], payload: list[str]
) -> None:
    answer = await getattr(router, method)(**options, vendor="vendor-a")
    assert answer.vendor == "vendor-a"
    assert all(getattr(answer, name) for name in payload), "a field the library does not know is dropped"
    assert [(call.provider, call.method) for call in vendor.ledger.calls] == [("vendor-a", method)]


async def test_a_vendor_that_failed_is_told_from_a_refusal(router: AsyncWebRouter, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.fail())
    with pytest.raises(GatewayProviderError) as failed:
        await router.search("q", vendor="vendor-a")
    assert failed.value.vendor == "vendor-a" and failed.value.request_id
