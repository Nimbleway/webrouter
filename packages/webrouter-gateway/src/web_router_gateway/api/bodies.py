"""A REST body, read and checked: the library's arguments for one method, plus ``provider`` and ``include_raw``.

Each method's body model is the library's own request model with those two fields added, so the OpenAPI schema
and the checks come from the same model. A field the Gateway does not take is refused with
``unsupported_parameter``; anything else the model rejects with ``invalid_request``, its details naming each field
and what was wrong, never the value sent.
"""

from __future__ import annotations

import functools
import json
from dataclasses import dataclass
from typing import Any, cast

from pydantic import BaseModel, Field, ValidationError, create_model

from web_router.routing.candidates import REQUEST_OF
from web_router.routing.contract import ToolName
from web_router_gateway.api import constants as c
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.constants_providers import PROFILE_AUTO
from web_router_gateway.execution import Call

PROVIDER_DESCRIPTION = "A backend this key may call, or 'auto' (the default) to let the Gateway's router choose."
INCLUDE_RAW_DESCRIPTION = "Return the backends' untouched payloads in 'raw'; left out by default."


@dataclass(frozen=True)
class Parsed:
    """One call to make, and whether its answer keeps ``raw``."""

    call: Call
    include_raw: bool


@functools.cache
def body_model(method: str) -> type[BaseModel]:
    """``method``'s request body: the library's request model, plus ``provider`` and ``include_raw``."""
    model: type[BaseModel] = create_model(
        f"{method.capitalize()}Body",
        __base__=REQUEST_OF[cast(ToolName, method)],
        provider=(str, Field(default=PROFILE_AUTO, min_length=1, description=PROVIDER_DESCRIPTION)),
        include_raw=(bool, Field(default=False, description=INCLUDE_RAW_DESCRIPTION)),
    )
    return model


def decode(raw: bytes) -> dict[str, Any]:
    """The body as a JSON object, or ``invalid_request``."""
    try:
        body = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        body = None
    if not isinstance(body, dict):
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_BAD_JSON)
    return body


def parse(method: str, body: dict[str, Any]) -> Parsed:
    """The call ``body`` asks for, checked against ``method``'s body model."""
    unsupported = sorted(c.UNSUPPORTED_FIELDS.intersection(body))
    if unsupported:
        raise ApiError(ApiCode.UNSUPPORTED_PARAMETER, c.MSG_UNSUPPORTED, {"fields": unsupported})
    try:
        checked = body_model(method).model_validate(body)
    except ValidationError as error:
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_BAD_FIELDS, {"errors": _errors(error)}) from None
    params = checked.model_dump(exclude_unset=True, exclude={c.PROVIDER_FIELD, c.INCLUDE_RAW_FIELD})
    provider: str = getattr(checked, c.PROVIDER_FIELD)
    include_raw = bool(getattr(checked, c.INCLUDE_RAW_FIELD))
    return Parsed(Call(method, params, provider, {c.INCLUDE_RAW_FIELD: include_raw}), include_raw)


def _errors(error: ValidationError) -> list[dict[str, str]]:
    """Where each field failed and how; the value sent is never echoed, since it may hold a URL or a query."""
    return [{"field": ".".join(str(part) for part in item["loc"]), "type": item["type"]} for item in error.errors()]
