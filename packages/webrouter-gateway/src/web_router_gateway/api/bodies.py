"""A REST body, read and checked: the library's arguments for one method, plus ``vendor`` and ``include_raw``.

Each method's body model is the library's own request model with those two fields added, so the OpenAPI schema
and the checks come from the same model. A field the Gateway does not take is refused with
``unsupported_parameter``, and so is ``provider``, the older name of ``vendor``; anything else the model rejects
with ``invalid_request``, its details naming each field and what was wrong, never the value sent.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field, ValidationError, create_model

from web_router.constants_modes import ID_SEP
from web_router_gateway.api import constants as c
from web_router_gateway.api.names import refuse_old_names
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.constants_providers import PROFILE_AUTO
from web_router_gateway.execution import Call
from web_router_gateway.execution.constants import LIVE_DATA, REQUESTS
from web_router_gateway.execution.grants import backend

VENDOR_DESCRIPTION = (
    "A backend this key may call, in any case and optionally pinned to one of its modes as backend:mode, "
    "or 'auto' (the default) to let the Gateway's router choose."
)
LIVE_DATA_VENDOR_DESCRIPTION = "The live data backend that runs the source, in any case; one this key may call."
INCLUDE_RAW_DESCRIPTION = (
    "Return the backends' untouched payloads in 'raw'; left out by default, and from any response with a failed URL"
    " or input."
)


@dataclass(frozen=True)
class Parsed:
    """One call to make, and whether its answer keeps ``raw``."""

    call: Call
    include_raw: bool


@functools.cache
def body_model(method: str) -> type[BaseModel]:
    """``method``'s request body: the library's request model, plus ``vendor`` and ``include_raw``."""
    vendor = Field(default=PROFILE_AUTO, min_length=1, description=VENDOR_DESCRIPTION)
    if method == LIVE_DATA:  # a run has no chain to choose from: its backend is named
        vendor = Field(min_length=1, description=LIVE_DATA_VENDOR_DESCRIPTION)
    model: type[BaseModel] = create_model(
        f"{method.title().replace('_', '')}Body",
        __base__=REQUESTS[method],
        vendor=(str, vendor),
        include_raw=(bool, Field(default=False, description=INCLUDE_RAW_DESCRIPTION)),
    )
    return model


def check_live_data_backend(vendor: str) -> None:
    """Refuse a live data ``vendor`` that is not one backend's bare name: ``auto``, or one with a method or mode."""
    if backend(vendor) == PROFILE_AUTO or ID_SEP in vendor:
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_LIVE_DATA_BACKEND)


def parse(method: str, body: dict[str, Any]) -> Parsed:
    """The call ``body`` asks for, checked against ``method``'s body model."""
    refuse_old_names(body)
    for fields, message in ((c.UNSUPPORTED_FIELDS, c.MSG_UNSUPPORTED), (c.NOT_YET_FIELDS, c.MSG_NOT_YET)):
        unsupported = sorted(fields.intersection(body))
        if unsupported:
            names = ", ".join(unsupported)
            raise ApiError(ApiCode.UNSUPPORTED_PARAMETER, message.format(fields=names), {"fields": unsupported})
    try:
        checked = body_model(method).model_validate(body)
    except ValidationError as error:
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_BAD_FIELDS, {"errors": errors_of(error)}) from None
    params = checked.model_dump(exclude_unset=True, exclude={c.VENDOR_FIELD, c.INCLUDE_RAW_FIELD})
    vendor: str = getattr(checked, c.VENDOR_FIELD)
    if method == LIVE_DATA:
        check_live_data_backend(vendor)
    include_raw = bool(getattr(checked, c.INCLUDE_RAW_FIELD))
    return Parsed(Call(method, params, vendor, {c.INCLUDE_RAW_FIELD: include_raw}), include_raw)


def errors_of(error: ValidationError) -> list[dict[str, str]]:
    """Where each field failed and how; the value sent is never echoed, since it may hold a URL or a query."""
    return [{"field": ".".join(str(part) for part in item["loc"]), "type": item["type"]} for item in error.errors()]
