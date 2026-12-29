"""The REST data plane's OpenAPI 3.1 document, built from the same models that check each request.

Request bodies are the body models of :mod:`.bodies`, less the fields the Gateway refuses; responses are the
library's response models. Every error status a route can answer with is listed with the registry's codes for it,
so a client generated from this document knows each refusal it can meet. A contract test pins the document.
"""

from __future__ import annotations

import functools
from collections import defaultdict
from typing import Any

from pydantic import BaseModel
from pydantic.json_schema import JsonSchemaMode, models_json_schema

from web_router_gateway.api import constants as c
from web_router_gateway.api.bodies import body_model
from web_router_gateway.api.names import vendor_schema
from web_router_gateway.api.openapi_me import ME_CODES, ME_SCHEMA, NULLABLE_STRING, me_paths
from web_router_gateway.api.openapi_me_keys import MEMBER_CODES, MEMBER_SCHEMAS, MEMBER_SCHEME, member_paths
from web_router_gateway.api.openapi_parts import CATALOGUE_MODELS, RESPONSE_OF, SUMMARIES, catalogue_paths
from web_router_gateway.api.registry import ERRORS
from web_router_gateway.api.routes import METHODS, REQUEST_ID
from web_router_gateway.requests.errors import STATUS_PATH
from web_router_gateway.requests.states import ClaimState

API_VERSION = "1"
REF = "#/components/schemas/{model}"
ERROR_REF = "#/components/schemas/Error"
CALL_CODES = frozenset(ERRORS) - MEMBER_CODES
ERROR_SCHEMA = {
    "type": "object",
    "required": ["error"],
    "properties": {
        "error": {
            "type": "object",
            "required": ["code", "message", "request_id", "details"],
            "properties": {
                "code": {"type": "string", "enum": sorted(ERRORS)},
                "message": {"type": "string"},
                "request_id": {"type": "string"},
                "details": {
                    "type": "object",
                    "description": "Caller-safe facts; 'retryable' is true on a refusal to wait out.",
                },
            },
        }
    },
}


STATUS_SCHEMA = {
    "type": "object",
    "required": ["request_id", "operation", "state", "created_at", "completed_at", "status_code"],
    "properties": {
        "request_id": {"type": "string"},
        "operation": {"type": "string"},
        "state": {"type": "string", "enum": [state.value for state in ClaimState]},
        "created_at": {"type": "string", "format": "date-time"},
        "completed_at": {**NULLABLE_STRING, "format": "date-time"},
        "status_code": {"type": ["integer", "null"]},
    },
}


STATUS_CODES = frozenset(
    {
        "invalid_key",
        "key_expired",
        "key_disabled",
        "ip_not_allowed",
        "not_ready",
        "request_not_found",
        "route_not_found",
        "idempotency_store_unavailable",
    }
)
"""The refusals a status read can meet: a key the middleware turns away, or one used outside its client ranges, an
unknown ID, an ID that is not a request ID at all (no route serves it) and an unreachable store."""


def _header(description: str) -> dict[str, Any]:
    return {"description": description, "schema": {"type": "string"}}


USAGE_HEADERS = {
    REQUEST_ID: _header("This request's ID; read its status at " + STATUS_PATH + "."),
    c.HEADER_COST_USD: _header("What this call was charged, in US dollars."),
    c.HEADER_COST_SOURCE: _header("Where the charge came from, as the response's cost_source; absent when unknown."),
}
RETRY_AFTER_HEADER = {
    "description": "Seconds to wait before retrying a refusal whose details say retryable.",
    "schema": {"type": "integer"},
}
IDEMPOTENCY_PARAMETER = {
    "name": c.HEADER_IDEMPOTENCY_KEY,
    "in": "header",
    "required": False,
    "description": "Retry this call safely: the same key with the same body never runs it twice.",
    "schema": {"type": "string", "minLength": 1, "maxLength": 255},
}


@functools.cache
def openapi_document() -> dict[str, Any]:
    """The whole document; built once."""
    bodies: list[tuple[type[BaseModel], JsonSchemaMode]] = [(body_model(m), "validation") for m in METHODS]
    responses = [*(RESPONSE_OF[m] for m in METHODS), *CATALOGUE_MODELS]
    models = bodies + [(model, "serialization") for model in responses]
    _, schemas = models_json_schema(models, ref_template=REF)
    components: dict[str, Any] = dict(schemas.get("$defs", {}))
    for schema in components.values():  # each library model that names its backend
        vendor_schema(schema)
    for method in METHODS:
        _drop_unsupported(components[body_model(method).__name__])
    components["ExtractBody"]["properties"][c.URLS_FIELD]["maxItems"] = c.MAX_URLS
    components["Error"] = ERROR_SCHEMA
    components["RequestStatus"], components["Me"] = STATUS_SCHEMA, ME_SCHEMA
    components |= MEMBER_SCHEMAS
    paths: dict[str, Any] = {c.OPERATION_PATH.format(method=m): {"post": _operation(m)} for m in METHODS}
    paths |= {**catalogue_paths(REF, _error_responses), STATUS_PATH: {"get": _status_operation()}}
    paths |= me_paths(_error_responses(ME_CODES)) | member_paths(_error_responses)
    return {
        "openapi": "3.1.0",
        "info": {"title": "WebRouter Gateway", "version": API_VERSION},
        "components": {
            "schemas": dict(sorted(components.items())),
            "securitySchemes": {name: {"type": "http", "scheme": "bearer"} for name in ("virtualKey", MEMBER_SCHEME)},
        },
        "security": [{"virtualKey": []}],
        "paths": paths,
    }


def _status_operation() -> dict[str, Any]:
    ok = {
        "description": "Where a call made with an Idempotency-Key stands; only the key that made it can read it.",
        "content": {"application/json": {"schema": {"$ref": REF.format(model="RequestStatus")}}},
    }
    return {
        "operationId": "request_status",
        "summary": "A call's status",
        "parameters": [
            {
                "name": "request_id",
                "in": "path",
                "required": True,
                "schema": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
            }
        ],
        "responses": {"200": ok, **_error_responses(STATUS_CODES)},
    }


def _drop_unsupported(schema: dict[str, Any]) -> None:
    """Leave out the fields the Gateway refuses, so a generated client never sends one."""
    for name in c.UNSUPPORTED_FIELDS:
        schema.get("properties", {}).pop(name, None)
    if "required" in schema:
        schema["required"] = [name for name in schema["required"] if name not in c.UNSUPPORTED_FIELDS]


def _operation(method: str) -> dict[str, Any]:
    body = {"$ref": REF.format(model=body_model(method).__name__)}
    ok = {
        "description": "The call's answer; 'raw' is present only when include_raw was true.",
        "headers": USAGE_HEADERS,
        "content": {"application/json": {"schema": {"$ref": REF.format(model=RESPONSE_OF[method].__name__)}}},
    }
    return {
        "operationId": method,
        "summary": SUMMARIES[method],
        "parameters": [IDEMPOTENCY_PARAMETER],
        "requestBody": {"required": True, "content": {"application/json": {"schema": body}}},
        "responses": {"200": ok, **_error_responses()},
    }


def _error_responses(only: frozenset[str] = CALL_CODES) -> dict[str, Any]:
    """One entry per error status, naming every code in ``only`` that has that status."""
    by_status: dict[int, list[str]] = defaultdict(list)
    for code, spec in ERRORS.items():
        if code in only:
            by_status[spec.status].append(code)
    error = {"application/json": {"schema": {"$ref": ERROR_REF}}}
    responses: dict[str, Any] = {}
    for status, codes in sorted(by_status.items()):
        entry: dict[str, Any] = {"description": "Codes: " + ", ".join(sorted(codes)) + ".", "content": error}
        if any(ERRORS[code].retryable for code in codes):
            entry["headers"] = {c.HEADER_RETRY_AFTER: RETRY_AFTER_HEADER}
        responses[str(status)] = entry
    return responses
