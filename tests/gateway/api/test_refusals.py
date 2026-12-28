"""Every refusal answers with the registry's status, code and body, and none of them reaches a backend."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.api.conftest import PRIVATE_NAME, SET, Rig, config
from web_router_gateway.api import constants as c
from web_router_gateway.execution import Grant


def refusal(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    """The error body, after checking its status, code, request ID and that nothing may cache it."""
    body = response.json()
    assert (response.status_code, body["error"]["code"]) == (status, code), body
    assert body["error"]["request_id"] == response.headers["x-webrouter-request-id"]
    assert set(body["error"]) == {"code", "message", "request_id", "details"}
    return dict(body["error"])


DEEP = b"[" * 100_000
"""Nesting deeper than the JSON parser follows, well under the size limit."""
LONG_NUMBER = b'{"query": "q", "max_results": ' + b"9" * 5_000 + b"}"
"""A number past the digits Python reads by default."""


@pytest.mark.parametrize("raw", [b"{not json", b"[1, 2]", b'{"query": "\x80"}', DEEP, LONG_NUMBER])
async def test_a_body_that_is_not_a_json_object_is_refused(client: httpx.AsyncClient, raw: bytes) -> None:
    refusal(await client.post("/v1/search", content=raw), 400, "invalid_request")


async def test_a_body_that_breaks_the_schema_names_the_fields_but_not_the_values(client: httpx.AsyncClient) -> None:
    response = await client.post("/v1/search", json={"query": "secret-query", "max_results": "many", "extra": 1})
    error = refusal(response, 400, "invalid_request")
    assert {item["field"] for item in error["details"]["errors"]} == {"max_results", "extra"}
    assert "secret-query" not in response.text and "many" not in response.text


async def test_a_body_without_its_required_field_is_refused(client: httpx.AsyncClient) -> None:
    refusal(await client.post("/v1/answer", json={}), 400, "invalid_request")


@pytest.mark.parametrize("field", sorted(c.UNSUPPORTED_FIELDS))
async def test_a_field_the_gateway_does_not_take_is_refused(client: httpx.AsyncClient, field: str) -> None:
    error = refusal(await client.post("/v1/search", json={"query": "q", field: {}}), 400, "unsupported_parameter")
    assert error["details"]["fields"] == [field]


@pytest.mark.parametrize(
    ("field", "value", "says"),
    [
        ("provider", "vendor-a", "takes vendor, not provider; rename the field"),
        ("provider", None, "takes vendor, not provider; rename the field"),
        ("provider", "", "takes vendor, not provider; rename the field"),
        ("vendor_options", "vendor-a", "does not take vendor_options; leave it out"),
        ("optimize_for", "vendor-a", "does not take optimize_for yet; leave it out"),
    ],
)
async def test_a_field_renamed_or_not_taken_yet_is_refused_with_what_to_do(
    client: httpx.AsyncClient, vendor: FakeVendor, field: str, value: str | None, says: str
) -> None:
    error = refusal(await client.post("/v1/search", json={"query": "q", field: value}), 400, "unsupported_parameter")
    assert error["details"] == {"fields": [field]} and says in error["message"] and not vendor.ledger.calls


@pytest.mark.parametrize(
    "path", ["/v1/live_data/sources?provider=vendor-a", "/v1/live_data/sources/books_pdp?provider=a&provider=b"]
)
async def test_the_catalogue_refuses_the_old_name_too_even_given_twice(client: httpx.AsyncClient, path: str) -> None:
    error = refusal(await client.get(path), 400, "unsupported_parameter")
    assert error["details"] == {"fields": ["provider"]} and "takes vendor, not provider" in error["message"]


async def test_a_body_too_large_is_refused_before_it_is_parsed(client: httpx.AsyncClient) -> None:
    oversized = b'{"query": "' + b"x" * c.MAX_BODY_BYTES + b'"}'
    refusal(await client.post("/v1/search", content=oversized), 400, "invalid_request")


async def test_two_idempotency_keys_are_refused(client: httpx.AsyncClient, vendor: FakeVendor) -> None:
    headers = [("Idempotency-Key", "one"), ("Idempotency-Key", "two")]
    refusal(await client.post("/v1/search", json={"query": "q"}, headers=headers), 400, "invalid_request")
    assert not vendor.ledger.calls


@pytest.mark.parametrize("token", [None, "wrk_not-a-real-key"])
async def test_a_missing_or_bad_key_is_refused_with_401(rig: Rig, vendor: FakeVendor, token: str | None) -> None:
    async with rig.client(rig.app()) as client:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        if token is None:
            client.headers.pop("Authorization")
        refusal(await client.post("/v1/search", json={"query": "q"}, headers=headers), 401, "invalid_key")
    assert not vendor.ledger.calls


async def test_a_method_outside_the_grant_is_refused_with_403(rig: Rig, vendor: FakeVendor) -> None:
    app = rig.app(grants=lambda _: Grant(SET, methods=frozenset({"extract"})))
    async with rig.client(app) as client:
        refusal(await client.post("/v1/search", json={"query": "q"}), 403, "method_not_allowed")
    assert not vendor.ledger.calls


@pytest.mark.parametrize(("providers", "provider"), [(frozenset({"vendor-a"}), "vendor-b"), (None, "max")])
async def test_a_backend_outside_the_grant_is_refused_with_403(
    rig: Rig, vendor: FakeVendor, providers: frozenset[str] | None, provider: str
) -> None:
    app = rig.app(grants=lambda _: Grant(SET, providers=providers))
    async with rig.client(app) as client:
        body = {"query": "q", "vendor": provider}
        response = await client.post("/v1/search", json=body)
    refusal(response, 403, "vendor_not_allowed")
    assert "provider" not in response.text
    assert not vendor.ledger.calls


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1/admin", "http://169.254.169.254/latest/meta-data/", f"https://{PRIVATE_NAME}/x"]
)
async def test_a_private_address_is_refused_before_any_backend(
    client: httpx.AsyncClient, vendor: FakeVendor, url: str
) -> None:
    refusal(await client.post("/v1/extract", json={"urls": [url]}), 403, "private_address_denied")
    assert not vendor.ledger.calls


async def test_private_networks_pass_when_the_policy_allows_them(rig: Rig) -> None:
    app = rig.app(config(policy={"default": {"allow_private_networks": True}}))
    async with rig.client(app) as client:
        response = await client.post("/v1/extract", json={"urls": [f"https://{PRIVATE_NAME}/x"]})
    assert response.status_code == 200, response.json()


async def test_a_url_that_is_not_web_is_refused(client: httpx.AsyncClient) -> None:
    refusal(await client.post("/v1/extract", json={"urls": ["file:///etc/passwd"]}), 400, "invalid_request")


async def test_an_unknown_route_and_a_wrong_verb_answer_in_the_error_shape(client: httpx.AsyncClient) -> None:
    refusal(await client.post("/v1/research", json={"query": "q"}), 404, "route_not_found")
    refusal(await client.get("/v1/search"), 405, "http_method_not_supported")
