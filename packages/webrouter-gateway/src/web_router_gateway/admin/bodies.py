"""Reading admin request bodies: one JSON object, size-capped, with only the fields a route takes.

Shared by every admin route, so each refuses a bad body the same way and never echoes what was sent.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse

from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.body import BodyRefused, json_object
from web_router_gateway.errors import REQUEST_ID_HEADER, error_body

MSG_BAD_BODY = "send a JSON object with the fields this route documents"
MAX_BODY_BYTES = 64 * 1024  # an admin body holds a name, an owner and a few budgets
MSG_BODY_TOO_LARGE = f"an admin request body is at most {MAX_BODY_BYTES} bytes"
MSG_UNSTORABLE = "a name or id holds a character the database cannot store"
# Not repeated: the field names a caller sent could be anything, a pasted secret included.
MSG_UNKNOWN_FIELD = "an unknown field was sent; this takes only: {fields}"


async def refusal(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AdminError):  # registered for AdminError only
        raise exc
    request_id = uuid.uuid4().hex
    headers = {REQUEST_ID_HEADER.decode(): request_id}
    return JSONResponse(error_body(exc.code.value, exc.message, request_id), status_code=exc.status, headers=headers)


def invalid() -> AdminError:
    return AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_BODY)


async def read_body(request: Request) -> dict[str, Any]:
    """The request's JSON object, at most :data:`MAX_BODY_BYTES`."""
    try:
        return await json_object(request, MAX_BODY_BYTES)
    except BodyRefused as refused:
        raise (AdminError(AdminCode.BODY_TOO_LARGE, MSG_BODY_TOO_LARGE) if refused.too_large else invalid()) from None


def only(body: dict[str, Any], fields: frozenset[str]) -> dict[str, Any]:
    """``body`` if every key is one of ``fields``: a misspelt field must not be dropped silently."""
    if not body.keys() <= fields:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_UNKNOWN_FIELD.format(fields=", ".join(sorted(fields))))
    return body


def as_list(value: object) -> list[Any]:
    if not isinstance(value, list):
        raise invalid()
    return value


def as_text(value: object) -> str:
    if not isinstance(value, str):
        raise invalid()
    return value


def storable(text: str) -> str:
    """``text``, refused if it holds a character the database cannot store."""
    try:
        text.encode()  # a lone surrogate, such as one a JSON escape sent, has no encoding
    except UnicodeEncodeError:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_UNSTORABLE) from None
    if "\x00" in text:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_UNSTORABLE)
    return text


def storable_values(values: Iterable[object]) -> None:
    """Refuse text the database cannot store in any of ``values``; values that are not text are left alone."""
    for value in values:
        if isinstance(value, str):
            storable(value)


def maybe_text(value: object) -> str | None:
    """An optional text field: ``None`` when absent, else storable text."""
    return None if value is None else storable(as_text(value))


def as_amount(value: object) -> str:
    """A dollar amount as text or a JSON number; :func:`budgets.limit_micros` checks its value."""
    if not isinstance(value, (str, int, float)):
        raise invalid()
    return str(value)


def as_whole(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise invalid()
    return value


def as_flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise invalid()
    return value
