"""The pinned OpenAPI document and the error registry every transport answers from.

The document is compared with ``openapi.snapshot.json``. After a deliberate change to the REST contract, write
``json.dumps(openapi_document(), indent=2, sort_keys=True)`` plus a newline over that file, and review the diff.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from tests.gateway.api.conftest import TEAM, Rig
from web_router.exceptions import ConfigurationError, UnsupportedParameterError
from web_router_gateway.api import ERRORS, ApiCode, failure_of, openapi_document, registry
from web_router_gateway.api.me_keys import ME_KEY_PATH, ME_KEYS_PATH
from web_router_gateway.api.openapi import STATUS_CODES
from web_router_gateway.api.openapi_me_keys import MEMBER_CODES
from web_router_gateway.auth import AuthCode, AuthError, create_virtual_key
from web_router_gateway.execution import ExecutionCode, ExecutionError
from web_router_gateway.limits import LimitCode, LimitError
from web_router_gateway.requests import ClaimCode, ClaimError

SNAPSHOT = Path(__file__).with_name("openapi.snapshot.json")
DESIGN_STATUS = {
    "invalid_request": 400,
    "unsupported_parameter": 400,
    "invalid_key": 401,
    "budget_exceeded": 402,
    "method_not_allowed": 403,
    "vendor_not_allowed": 403,
    "private_address_denied": 403,
    "request_in_progress": 409,
    "already_completed": 409,
    "outcome_uncertain": 409,
    "unpriced_denied": 422,
    "no_backend_configured": 422,
    "idempotency_conflict": 422,
    "budget_temporarily_reserved": 429,
    "rate_limited": 429,
    "concurrency_limited": 429,
    "lane_saturated": 429,
    "vendor_error": 502,
    "budget_store_unavailable": 503,
    "idempotency_store_unavailable": 503,
    "not_ready": 503,
    "gateway_stopping": 503,
}


def test_the_openapi_document_matches_its_snapshot() -> None:
    assert openapi_document() == json.loads(SNAPSHOT.read_text()), "the REST contract changed; see this module's doc"


def test_only_the_member_key_routes_list_the_member_key_codes() -> None:
    listed = {
        path
        for path, methods in openapi_document()["paths"].items()
        for operation in methods.values()
        for answer in operation["responses"].values()
        if any(code in answer["description"] for code in MEMBER_CODES)
    }
    assert listed == {ME_KEYS_PATH, ME_KEY_PATH}


async def test_the_document_is_served_to_a_key(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/openapi.json")
    assert response.status_code == 200 and response.json() == openapi_document()


def test_the_document_never_offers_a_refused_field() -> None:
    schemas = openapi_document()["components"]["schemas"]
    for name in ("SearchBody", "ExtractBody", "AnswerBody"):
        assert not {"provider_options", "profile", "prefer", "mode"} & set(schemas[name]["properties"])
        assert {"vendor", "include_raw"} <= set(schemas[name]["properties"])


def test_no_schema_or_parameter_names_a_provider() -> None:
    document = openapi_document()
    for name, schema in document["components"]["schemas"].items():
        assert "provider" not in schema.get("properties", {}) and "provider" not in schema.get("required", []), name
    names = {
        one["name"] for path in document["paths"].values() for op in path.values() for one in op.get("parameters", [])
    }
    assert "vendor" in names and "provider" not in names


def test_every_code_has_the_status_the_contract_names() -> None:
    assert {code: ERRORS[code].status for code in DESIGN_STATUS} == DESIGN_STATUS


def test_every_source_of_codes_is_in_the_registry() -> None:
    sources = (AuthCode, ExecutionCode, ClaimCode, LimitCode, ApiCode)
    assert {code.value for source in sources for code in source} == set(ERRORS)


@pytest.mark.parametrize(
    ("error", "code", "retry_after"),
    [
        (AuthError(AuthCode.NOT_READY), "not_ready", "1"),
        (ExecutionError(ExecutionCode.BUDGET_TEMPORARILY_RESERVED, retry_after=7), "budget_temporarily_reserved", "7"),
        (ClaimError(ClaimCode.IN_PROGRESS, "a" * 32), "request_in_progress", "1"),
        (LimitError(LimitCode.RATE_LIMITED, "key", 2.2), "rate_limited", "3"),
        (ClaimError(ClaimCode.STORE_UNAVAILABLE, retryable=False), "idempotency_store_unavailable", None),
        (UnsupportedParameterError("vendor-a", ["country"]), "unsupported_parameter", None),
        (ConfigurationError("no key for vendor-a"), "no_backend_configured", None),
        (RuntimeError("a vendor's own words"), "internal_error", None),
    ],
)
def test_any_error_becomes_a_registered_failure(error: Exception, code: str, retry_after: str | None) -> None:
    failure = failure_of(error)
    body = failure.body("req")["error"]
    assert (failure.code, failure.headers().get("Retry-After")) == (code, retry_after)
    assert failure.status == ERRORS[code].status and "vendor" not in body["message"]  # type: ignore[index]


def test_a_code_registered_twice_with_another_status_stops_the_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(registry.API_STATUS, ApiCode.INVALID_REQUEST, 422)
    with pytest.raises(RuntimeError, match="invalid_request"):
        registry._registry()


def test_the_status_route_lists_only_the_refusals_it_can_meet() -> None:
    responses = openapi_document()["paths"]["/v1/requests/{request_id}"]["get"]["responses"]
    assert set(responses) == {"200", "401", "403", "404", "503"}
    assert set(ERRORS) >= STATUS_CODES


async def test_a_range_restricted_key_reading_a_status_elsewhere_gets_a_documented_403(rig: Rig) -> None:
    token = create_virtual_key(rig.engine, team=TEAM, allowed_cidrs=("10.0.0.0/8",)).token
    async with rig.client(rig.app(), token) as client:
        response = await client.get("/v1/requests/" + "0" * 32)
    documented = openapi_document()["paths"]["/v1/requests/{request_id}"]["get"]["responses"]["403"]
    assert response.status_code == 403
    assert response.json()["error"]["code"] in documented["description"]


async def test_an_id_that_is_not_a_request_id_answers_a_documented_404(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/requests/not-a-request-id")
    documented = openapi_document()["paths"]["/v1/requests/{request_id}"]["get"]["responses"]["404"]
    assert response.status_code == 404
    assert response.json()["error"]["code"] in documented["description"]
