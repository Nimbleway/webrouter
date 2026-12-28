"""The three calls answer with the library's response models, the usage headers and nothing the caller left out."""

from __future__ import annotations

from decimal import Decimal
from typing import cast

import httpx
import pytest
from starlette.requests import Request

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider.providers import FakeExtract
from tests.gateway.api.test_refusals import refusal
from web_router import ExtractFailure, ExtractResponse
from web_router.types import ExtractedDocument, ExtractRequest
from web_router.types_errors import ProviderErrorKind
from web_router_gateway.api.constants import MSG_FAILURE
from web_router_gateway.api.routes import _principal, usd
from web_router_gateway.auth import AuthCode, AuthError


async def test_search_answers_with_results_and_usage_headers(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.ok(0.0015))
    response = await client.post("/v1/search", json={"query": "webrouter"})
    body = response.json()
    assert response.status_code == 200, body
    assert body["vendor"] == "vendor-a" and body["results"]
    assert "raw" not in body and "provider" not in body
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
    response = await client.post("/v1/search", json={"query": "webrouter", "vendor": "vendor-b"})
    assert response.status_code == 200 and response.json()["vendor"] == "vendor-b"
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-b"]


def test_usd_is_a_plain_decimal() -> None:
    assert [usd(0), usd(1500), usd(2_000_000)] == ["0", "0.0015", "2"]


def test_a_request_the_middleware_did_not_authenticate_is_refused() -> None:
    with pytest.raises(AuthError) as caught:
        _principal(Request({"type": "http", "state": {}}))
    assert caught.value.code is AuthCode.INVALID_KEY


BACKEND_TEXT = "backend-text-0f3c"
"""Words only the fake backend wrote, to look for in the answer."""


@pytest.mark.parametrize("include_raw", [False, True], ids=["shaped", "raw"])
@pytest.mark.parametrize("kind", ["auth", "upstream"])
async def test_a_failed_urls_backend_text_never_reaches_the_caller(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, kind: str, include_raw: bool
) -> None:
    """A response with a failed URL leaves out the raw payload."""
    alone = {"urls": ["https://docs.example/a"], "vendor": "vendor-a", "include_raw": True}
    served = await client.post("/v1/extract", json=alone)
    assert served.json()["raw"], "a response with no failed URL keeps its raw payload"
    page = served.json()["documents"][0]
    failure = ExtractFailure(url="https://docs.example/b", error=BACKEND_TEXT, kind=cast(ProviderErrorKind, kind))
    failure.status_code = 403

    async def one_failed(self: FakeExtract, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        documents = [ExtractedDocument(**page) for url in urls if url == page["url"]]
        failures = [failure for url in urls if url == failure.url]  # the library sends each URL on its own
        raw = [{"url": f.url, "error": BACKEND_TEXT} for f in failures] or [{"url": page["url"]}]
        return ExtractResponse(provider="vendor-a", documents=documents, failures=failures, raw=raw)

    monkeypatch.setattr(FakeExtract, "_aextract", one_failed)
    body = {"urls": ["https://docs.example/a", "https://docs.example/b"], "vendor": "vendor-a"}
    body["include_raw"] = include_raw
    retry = {"Idempotency-Key": f"failed-url-{kind}"}
    response = await client.post("/v1/extract", json=body, headers=retry)
    assert response.status_code == 200 and BACKEND_TEXT not in response.text
    again = await client.post("/v1/extract", json=body, headers=retry)
    assert again.status_code == 409 and BACKEND_TEXT not in again.text, "a retry carries no response body"
    sent = response.json()
    assert "raw" not in sent
    assert sent["documents"] == [page], "the page that came back is untouched"
    assert sent["failures"] == [
        {"url": "https://docs.example/b", "error": MSG_FAILURE.format(kind=kind), "kind": kind, "status_code": 403}
    ]


async def test_a_call_every_backend_fails_is_a_502(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    for name in ("vendor-a", "vendor-b"):
        vendor.script(name, "search", Step.fail(503))
    response = await client.post("/v1/search", json={"query": "q"})
    refusal(response, 502, "vendor_error")
    assert "vendor-a" not in response.text and "vendor-b" not in response.text and "provider" not in response.text
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-a", "vendor-b"]
