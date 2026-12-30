"""The library's own Gateway mode calling the real REST app in process, so a rename on one side alone fails here."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.api.conftest import Rig
from web_router import AsyncWebRouter, GatewayError, GatewayVendorError, InvalidParameterError
from web_router_gateway.execution import dispatch as dispatch_module
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError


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
async def test_each_method_is_served_and_read_and_runs_once_under_one_retry_key(
    router: AsyncWebRouter, vendor: FakeVendor, method: str, options: dict[str, Any], payload: list[str]
) -> None:
    answer = await getattr(router, method)(**options, vendor="vendor-a", idempotency_key="once")
    assert answer.vendor == "vendor-a"
    assert all(getattr(answer, name) for name in payload), "a field the library does not know is dropped"
    with pytest.raises(GatewayError, match="already_completed"):
        await getattr(router, method)(**options, vendor="vendor-a", idempotency_key="once")
    assert [(call.provider, call.method) for call in vendor.ledger.calls] == [("vendor-a", method)]


async def test_a_vendor_that_failed_is_told_from_a_refusal(router: AsyncWebRouter, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.fail())
    with pytest.raises(GatewayVendorError) as failed:
        await router.search("q", vendor="vendor-a")
    assert (failed.value.vendor, failed.value.code) == ("vendor-a", "vendor_error") and failed.value.request_id


async def test_a_failed_call_is_not_run_again_under_its_key(router: AsyncWebRouter, vendor: FakeVendor) -> None:
    """A vendor may bill a call it failed; the timeout is the caller's own wait, not an input."""
    vendor.script("vendor-a", "search", Step.fail())
    with pytest.raises(GatewayVendorError) as failed:
        await router.search("q", vendor="vendor-a", idempotency_key="once")
    with pytest.raises(GatewayError, match="already_completed") as repeated:
        await router.search("q", vendor="vendor-a", timeout=9, idempotency_key="once")
    assert repeated.value.details["original_request_id"] == failed.value.request_id
    assert [call.subject for call in vendor.ledger.calls] == ["q"]


async def test_a_call_whose_outcome_was_not_recorded_is_not_run_again(
    router: AsyncWebRouter, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    def store_down(*_: object) -> None:
        raise ExecutionError(ExecutionCode.SETTLEMENT_UNAVAILABLE)

    monkeypatch.setattr(dispatch_module, "settle_call", store_down)
    for code in ("settlement_unavailable", "outcome_uncertain"):
        with pytest.raises(GatewayError, match=code):
            await router.search("q", vendor="vendor-a", idempotency_key="once")
    assert len(vendor.ledger.calls) == 1


BARE = [
    "docs.example/p",
    " https://docs.example/q ",
    "docs.example/r?next=https://docs.example/s",
    "docs.example:443/t",
]


async def test_an_address_with_no_scheme_or_with_spaces_is_read_and_keeps_its_name(router: AsyncWebRouter) -> None:
    """A Gateway refuses the whole request for one, where a direct router passes each to the vendor as given."""
    urls = [*BARE, "https://docs.example/p", "http://docs.example/v"]
    answer = await router.extract(urls, vendor="vendor-a")
    assert sorted(page.url for page in answer.documents) == sorted(urls) and answer.failures == []


async def test_a_url_no_vendor_could_fetch_fails_alone_and_unsent(router: AsyncWebRouter, vendor: FakeVendor) -> None:
    refused = ["file:///etc/passwd", "host:8080/path", "\n", "/path"]
    answer = await router.extract(["https://docs.example/p", *refused], vendor="vendor-a")
    assert [page.url for page in answer.documents] == ["https://docs.example/p"]
    assert [(failure.url, failure.kind) for failure in answer.failures] == [(url, "bad_request") for url in refused]
    with pytest.raises(InvalidParameterError, match="urls"):
        await router.extract("\n", vendor="vendor-a")
    assert [call.subject for call in vendor.ledger.calls] == ["https://docs.example/p"]
