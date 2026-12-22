"""The errors the Nimble client raises, and when it retries a request.

Kept apart from :mod:`web_router.providers._nimble_http` so that module stays
small. The classes keep the shapes callers and :func:`~web_router.types_errors.classify`
read: a status error carries ``status_code`` and the ``response``, a connection
error is raised from the ``httpx`` error that caused it, and a timeout is a
connection error whose class name says so.
"""

from __future__ import annotations

import email.utils
import json
import time
from random import random

import httpx

from web_router.constants_nimble import (
    NIMBLE_INITIAL_RETRY_DELAY,
    NIMBLE_MAX_RETRY_AFTER,
    NIMBLE_MAX_RETRY_DELAY,
    NIMBLE_RETRY_STATUSES,
    NIMBLE_SHOULD_RETRY_HEADER,
)


class NimbleAPIError(Exception):
    """A Nimble request that failed: refused, or never answered."""

    def __init__(self, message: str, request: httpx.Request, *, body: object | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.request = request
        self.body = body


class NimbleStatusError(NimbleAPIError):
    """Nimble answered with a status other than 2xx: a redirect, a 4xx or a 5xx."""

    def __init__(self, message: str, *, response: httpx.Response, body: object | None) -> None:
        super().__init__(message, response.request, body=body)
        self.response = response
        self.status_code = response.status_code


class NimbleNotFoundError(NimbleStatusError):
    """Nimble answered 404: an unknown template, run or agent."""


class NimbleConnectionError(NimbleAPIError):
    """No answer came back; the ``httpx`` error that stopped it is ``__cause__``."""

    def __init__(self, request: httpx.Request, *, message: str = "Connection error.") -> None:
        super().__init__(message, request)


class NimbleTimeoutError(NimbleConnectionError):
    """The request ran out of time before Nimble answered."""

    def __init__(self, request: httpx.Request) -> None:
        super().__init__(request, message="Request timed out.")


def status_error(response: httpx.Response) -> NimbleStatusError:
    """The error for an answer other than 2xx, its body decoded where it is JSON."""
    text = response.text.strip()
    body: object = text
    try:
        body = json.loads(text)
        message = f"Error code: {response.status_code} - {body}"
    except ValueError:
        message = text or f"Error code: {response.status_code}"
    kind = NimbleNotFoundError if response.status_code == httpx.codes.NOT_FOUND else NimbleStatusError
    return kind(message, response=response, body=body)


def should_retry(response: httpx.Response) -> bool:
    """Whether an error answer is worth another try: the server's say-so first, then its status."""
    told = response.headers.get(NIMBLE_SHOULD_RETRY_HEADER)
    if told in ("true", "false"):
        return bool(told == "true")
    return response.status_code in NIMBLE_RETRY_STATUSES or response.is_server_error


def retry_delay(retries_taken: int, headers: httpx.Headers | None) -> float:
    """Seconds to wait before the next try: what the server asked, if reasonable, else a jittered backoff."""
    asked = _retry_after(headers)
    if asked is not None and 0 < asked <= NIMBLE_MAX_RETRY_AFTER:
        return asked
    backoff = min(NIMBLE_INITIAL_RETRY_DELAY * pow(2.0, min(retries_taken, 1000)), NIMBLE_MAX_RETRY_DELAY)
    return max(0.0, backoff * (1 - 0.25 * random()))


def _retry_after(headers: httpx.Headers | None) -> float | None:
    """Seconds from ``retry-after-ms``, else ``retry-after`` as seconds or an HTTP date; ``None`` when absent."""
    if headers is None:
        return None
    for name, scale in (("retry-after-ms", 1000.0), ("retry-after", 1.0)):
        try:
            return float(headers.get(name)) / scale
        except (TypeError, ValueError):
            pass
    parsed = email.utils.parsedate_tz(headers.get("retry-after"))
    return None if parsed is None else float(email.utils.mktime_tz(parsed) - time.time())
