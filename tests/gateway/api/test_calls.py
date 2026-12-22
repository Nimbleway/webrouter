"""The three calls answer with the library's response models, the usage headers and nothing the caller left out."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import cast

import httpx
import pytest
from starlette.requests import Request

from tests.fixtures.fake_provider import FakeVendor, Step
from web_router import ExtractFailure, ExtractResponse
from web_router.types_errors import ProviderErrorKind
from web_router_gateway.api.bodies import Parsed
from web_router_gateway.api.constants import MSG_FAILURE
from web_router_gateway.api.routes import _principal, _success, usd
from web_router_gateway.auth import AuthCode, AuthError
from web_router_gateway.execution import Call, Executed


async def test_search_answers_with_results_and_usage_headers(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.ok(0.0015))
    response = await client.post("/v1/search", json={"query": "webrouter"})
    body = response.json()
    assert response.status_code == 200, body
    assert body["provider"] == "vendor-a" and body["results"]
    assert "raw" not in body
    assert len(response.headers["x-webrouter-request-id"]) == 32
    assert Decimal(response.headers["x-webrouter-cost-usd"]) == Decimal("0.0015")
    assert response.headers["cache-control"] == "no-store"
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-a"]


async def test_extract_reads_a_public_url(client: httpx.AsyncClient, dns: list[str]) -> None:
    response = await client.post("/v1/extract", json={"urls": ["https://docs.example/page"]})
    assert response.status_code == 200, response.json()
    assert response.json()["documents"]
    assert response.headers["x-webrouter-cost-source"] == "reported"
    assert "docs.example" in dns


async def test_answer_answers_with_its_sources(client: httpx.AsyncClient) -> None:
    response = await client.post("/v1/answer", json={"query": "what is webrouter?"})
    assert response.status_code == 200, response.json()
    assert response.json()["answer"]


async def test_include_raw_keeps_the_backends_payload(client: httpx.AsyncClient) -> None:
    response = await client.post("/v1/search", json={"query": "webrouter", "include_raw": True})
    assert response.status_code == 200 and "raw" in response.json()


async def test_a_named_backend_is_the_only_one_called(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    response = await client.post("/v1/search", json={"query": "webrouter", "provider": "vendor-b"})
    assert response.status_code == 200 and response.json()["provider"] == "vendor-b"
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-b"]


def test_usd_is_a_plain_decimal() -> None:
    assert [usd(0), usd(1500), usd(2_000_000)] == ["0", "0.0015", "2"]


def test_a_request_the_middleware_did_not_authenticate_is_refused() -> None:
    with pytest.raises(AuthError) as caught:
        _principal(Request({"type": "http", "state": {}}))
    assert caught.value.code is AuthCode.INVALID_KEY


@pytest.mark.parametrize("kind", ["auth", "upstream"])
def test_a_failed_urls_vendor_text_never_reaches_the_caller(kind: str) -> None:
    leak = "403 for https://store.example/f?X-Amz-Signature=abc&api_key=sk-live-123"
    failure = ExtractFailure(url="https://docs.example/a", error=leak, kind=cast(ProviderErrorKind, kind))
    response = ExtractResponse(provider="vendor-a", failures=[failure])
    call = Call("extract", {"urls": ["https://docs.example/a"]}, "auto")
    rendered = _success(Executed(response, 0), Parsed(call, include_raw=False), "r1")
    sent = json.loads(bytes(rendered.body))["failures"]
    assert [(item["error"], item["kind"]) for item in sent] == [(MSG_FAILURE.format(kind=kind), kind)]
