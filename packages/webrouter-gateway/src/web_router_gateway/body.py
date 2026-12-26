"""What a JSON body may hold: one object read from a request, and text made fit for an answer."""

from __future__ import annotations

import json
from typing import Any

from starlette.requests import Request


def readable(text: str) -> str:
    """``text`` with a mark for each half of a character, which a page or a caller can send but no JSON can carry."""
    return text.encode("utf-8", "replace").decode()


class BodyRefused(Exception):
    """The body was too large, or not a JSON object; each app answers it with its own error."""

    def __init__(self, *, too_large: bool) -> None:
        super().__init__()
        self.too_large = too_large


async def json_object(request: Request, limit: int, *, optional: bool = False) -> dict[str, Any]:
    """The request's JSON object, read in chunks and refused once it passes ``limit`` bytes.

    An empty body is refused too, unless it is ``optional``: then it reads as an empty object.

    Raises:
        BodyRefused: past ``limit``, or not a JSON object, including text that is not UTF-8, a number too long
            to read and nesting too deep to follow.
    """
    raw = await read_body(request, limit)
    if optional and not raw:
        return {}
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):  # ValueError covers bad UTF-8 and a number past Python's digit limit
        body = None
    if not isinstance(body, dict):
        raise BodyRefused(too_large=False)
    return body


async def read_body(request: Request, limit: int) -> bytes:
    """The request's body, read in chunks and refused with :class:`BodyRefused` once it passes ``limit`` bytes."""
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > limit:  # checked before copying, so one huge chunk is never kept
            raise BodyRefused(too_large=True)
        raw += chunk
    return bytes(raw)
