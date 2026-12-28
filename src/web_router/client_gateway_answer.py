"""Reading a Gateway's HTTP answer: the library's response model, or the error it amounts to."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from web_router.constants_gateway import (
    EXTRA_FIELD_ERROR,
    GATEWAY_REQUEST_ID_HEADER,
    GATEWAY_UNREADABLE,
    GATEWAY_VENDOR_ERROR,
    GATEWAY_VENDOR_FIELD,
    MSG_GATEWAY_MAY_HAVE_BILLED,
    MSG_GATEWAY_NOT_AN_ERROR_BODY,
    MSG_GATEWAY_UNREADABLE,
)
from web_router.exceptions import WebRouterError
from web_router.exceptions_gateway import GatewayError, GatewayProviderError
from web_router.types_errors import RETRY_AFTER_HEADER

ResponseT = TypeVar("ResponseT", bound=BaseModel)


def read_answer(
    model: type[ResponseT], provider: str, status: int, headers: Mapping[str, str], body: bytes
) -> ResponseT:
    """The ``model`` a 200 carries; any other answer is raised as :func:`_refusal` reads it."""
    request_id = headers.get(GATEWAY_REQUEST_ID_HEADER)
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        data = None
    if status != 200:
        raise _refusal(provider, status, headers, data)
    if isinstance(data, dict):
        data["provider"] = data.pop(GATEWAY_VENDOR_FIELD, None)  # the models' own name for it
    try:
        return _known_fields(model, data)
    except ValidationError:
        pass  # raised below: pydantic's error quotes the answer
    message = MSG_GATEWAY_UNREADABLE + MSG_GATEWAY_MAY_HAVE_BILLED
    raise GatewayError(GATEWAY_UNREADABLE, message, status_code=status, request_id=request_id)


def _known_fields(model: type[ResponseT], data: Any) -> ResponseT:
    """``data`` as ``model``, without the fields a newer Gateway added, at any depth.

    The models refuse a field they do not have, and an answer already paid for must not be lost to one. Pydantic's
    per-call ``extra`` would do this, but only from 2.12, later than the oldest version web-router supports.
    """
    try:
        return model.model_validate(data)
    except ValidationError as error:
        unknown = [item["loc"] for item in error.errors() if item["type"] == EXTRA_FIELD_ERROR]
    for *parents, name in unknown:
        holder = data
        for part in parents:
            holder = holder[part]
        del holder[name]
    return model.model_validate(data)


def _refusal(provider: str, status: int, headers: Mapping[str, str], data: Any) -> WebRouterError:
    """The error an answer other than a 200 amounts to."""
    request_id = headers.get(GATEWAY_REQUEST_ID_HEADER)
    error = data.get("error") if isinstance(data, dict) else None
    if not isinstance(error, dict) or not isinstance(error.get("code"), str):  # a proxy's page, or no Gateway at all
        message = MSG_GATEWAY_NOT_AN_ERROR_BODY.format(status=status)
        if status >= 500:  # a proxy that gave up on a Gateway still running the call
            message += MSG_GATEWAY_MAY_HAVE_BILLED
        return GatewayError(GATEWAY_UNREADABLE, message, status_code=status, request_id=request_id)
    code, message = error["code"], str(error.get("message", ""))
    if code == GATEWAY_VENDOR_ERROR:
        return GatewayProviderError(provider, message, status_code=status, request_id=request_id)
    details = error.get("details")
    details = details if isinstance(details, dict) else {}
    wait = headers.get(RETRY_AFTER_HEADER, "")
    seconds = float(wait) if wait.isdecimal() else math.inf  # and float() itself gives inf for hundreds of digits
    return GatewayError(
        code,
        message,
        status_code=status,
        request_id=request_id,
        retryable=details.get("retryable") is True,
        retry_after=seconds if math.isfinite(seconds) else None,
        details=details,
    )
