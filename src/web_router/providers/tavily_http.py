"""What both Tavily classes share: its REST API over httpx, its anonymous tier, and the errors it answers with.

Tavily takes its timeout per call, and its two endpoints read it differently:
a search sends it only as the HTTP timeout, capped at
:data:`~web_router.constants_tavily.TAVILY_SEARCH_TIMEOUT_CAP`; an extract also
sends it in the body, where Tavily bounds its own fetching by it. A deadline in
force clamps it first -- see :func:`clamped_timeout`.
"""

from __future__ import annotations

import math
from typing import Any, ClassVar

import httpx

from web_router._environment import env_value
from web_router.constants import ENV_TAVILY_API_KEY, MSG_TAVILY_TOO_LITTLE_TIME, PROVIDER_TAVILY
from web_router.constants_tavily import (
    MSG_TAVILY_KEYLESS_LIMIT,
    MSG_TAVILY_SDK_OPTION,
    TAVILY_BASE_URL,
    TAVILY_ENV_HEADERS,
    TAVILY_FORBIDDEN_STATUSES,
    TAVILY_HEADER_FIELDS,
    TAVILY_KEYLESS_HEADERS,
    TAVILY_LIMIT_MARKER,
    TAVILY_SDK_ONLY_OPTIONS,
)
from web_router.exceptions import ConfigurationError, ProviderError
from web_router.providers._deadline import call_budget, current_deadline
from web_router.providers._http import _HttpProvider
from web_router.providers._utils import resolve_api_key
from web_router.types_errors import ERROR_KIND_AUTH, ERROR_KIND_RATE_LIMIT, ProviderErrorKind


def tavily_key(api_key: str | None, *, allow_keyless: bool, provider: str) -> str | None:
    """Tavily's key, or ``None`` to use its anonymous tier when that was asked for."""
    if not allow_keyless:
        return resolve_api_key(api_key, env_var=ENV_TAVILY_API_KEY, provider=provider)
    try:
        return resolve_api_key(api_key, env_var=ENV_TAVILY_API_KEY, provider=provider)
    except ConfigurationError:
        return None


def clamped_timeout(payload: dict[str, Any], default: float, minimum: float = 0.0) -> dict[str, Any]:
    """``payload`` with its ``timeout`` clamped to the time a deadline in force leaves.

    Tavily takes its timeout per call, so this is where a deadline reaches it.
    Applied after ``provider_options`` is merged in, so a longer timeout there
    cannot outlast the deadline; unset, ``default`` is clamped. With no
    deadline the payload is returned as built. Less time left than
    ``minimum``, the shortest timeout the endpoint accepts, is Tavily's own
    limit, so this member fails before sending -- not the deadline, which
    has not passed: an ``auto`` chain goes on to its next member.
    """
    if current_deadline() is not None:
        configured = payload.get("timeout")
        payload["timeout"] = call_budget(float(configured) if configured is not None else default)
        if payload["timeout"] < minimum:
            raise ProviderError(
                PROVIDER_TAVILY, MSG_TAVILY_TOO_LITTLE_TIME.format(left=payload["timeout"], minimum=minimum)
            )
    return payload


class TavilyHttp(_HttpProvider):
    """The client, key, timeout and error reading of a Tavily class; each class names its endpoint's settings."""

    base_url: ClassVar[str] = TAVILY_BASE_URL
    env_api_key: ClassVar[str | None] = ENV_TAVILY_API_KEY
    api_key_prefix: ClassVar[str] = "Bearer "

    default_timeout: ClassVar[float]
    """The timeout a call without one of its own takes."""
    timeout_cap: ClassVar[float | None] = None
    """The longest a call waits, whatever its timeout; ``None`` for no cap."""
    timeout_in_body: ClassVar[bool] = False
    """Whether the timeout is also a field of the body."""
    list_fields: ClassVar[tuple[str, ...]] = ("results",)
    """The answer's lists, set empty when Tavily leaves one out."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_base_url: str | None = None,
        timeout: float | None = None,
        allow_keyless: bool = False,
        **kwargs: Any,
    ) -> None:
        if refused := sorted(TAVILY_SDK_ONLY_OPTIONS & kwargs.keys()):
            raise ConfigurationError(MSG_TAVILY_SDK_OPTION.format(options=", ".join(f"{name}=" for name in refused)))
        self._allow_keyless = allow_keyless
        given = httpx.Headers(kwargs.pop("headers", None))
        super().__init__(api_key=api_key, base_url=api_base_url, **kwargs)
        self._timeout = timeout
        # Merged as httpx.Headers, whose names match in any case: a caller's own header replaces ours, never joins it.
        sent = httpx.Headers(self._client_kwargs["headers"])
        sent.update({header: value for env_var, header in TAVILY_ENV_HEADERS.items() if (value := env_value(env_var))})
        if self.api_key is None:
            sent.update(TAVILY_KEYLESS_HEADERS)
        sent.update(given)
        self._client_kwargs["headers"] = sent

    def _resolve_key(self, api_key: str | None) -> str | None:
        return tavily_key(api_key, allow_keyless=self._allow_keyless, provider=self.name)

    def _clamped(self) -> dict[str, Any]:
        """Nothing: the payload's own timeout, clamped as it was built, is the one each call sends."""
        return {}

    def _send(self, payload: dict[str, Any]) -> dict[str, Any]:
        """The request keywords for ``payload``: its body, its timeout, and the fields Tavily reads as headers."""
        body = dict(payload)
        headers = {
            header: str(value)
            for field, header in TAVILY_HEADER_FIELDS.items()
            if (value := body.pop(field, None)) is not None
        }
        timeout = body.get("timeout") if self.timeout_in_body else body.pop("timeout", None)
        timeout = float(timeout) if timeout is not None else self.default_timeout
        if self.timeout_in_body:
            body["timeout"] = timeout
        if self.timeout_cap is not None:
            timeout = min(timeout, self.timeout_cap)
        return {"json": body, "timeout": timeout, **({"headers": headers} if headers else {})}

    def _payload(self, response: httpx.Response) -> dict[str, Any]:
        """The answer, each of its lists present; a keyless tier's refusal or an HTTP error raised as its kind."""
        if not response.is_success and self.api_key is None and (limit := _keyless_refusal(response)) is not None:
            cause = httpx.HTTPStatusError(str(response.status_code), request=response.request, response=response)
            raise _keyless_error(self.name, limit, cause) from cause
        body = super()._payload(response)
        for field in self.list_fields:
            body.setdefault(field, [])
        return body

    def _error_kind(self, exc: httpx.HTTPStatusError) -> ProviderErrorKind | None:
        """A limit reached for a 403, 432 or 433 whose error says so, else a refused key; others by status."""
        if exc.response.status_code not in TAVILY_FORBIDDEN_STATUSES:
            return None
        return ERROR_KIND_RATE_LIMIT if TAVILY_LIMIT_MARKER in _detail(exc.response).lower() else ERROR_KIND_AUTH


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _detail(response: httpx.Response) -> str:
    """The error Tavily names in an error's body, ``{"detail": {"error": ...}}``; empty when it names none."""
    body = _json(response)
    detail = body.get("detail") if isinstance(body, dict) else None
    error = detail.get("error") if isinstance(detail, dict) else None
    return error if isinstance(error, str) else ""


def _keyless_refusal(response: httpx.Response) -> dict[str, Any] | None:
    """The ``error`` object a keyless call is refused with, ``{"error": {"code": ...}}``; ``None`` for any other."""
    body = _json(response)
    error = body.get("error") if isinstance(body, dict) else None
    return error if isinstance(error, dict) and isinstance(error.get("code"), str) else None


def _keyless_error(provider: str, limit: dict[str, Any], cause: httpx.HTTPStatusError) -> ProviderError:
    """A rate limit, as the SDK raised every keyless refusal; a valid wait in the body wins over ``Retry-After``."""
    message = MSG_TAVILY_KEYLESS_LIMIT.format(code=limit["code"], message=limit.get("message") or "")
    error = ProviderError(provider, message, original=cause, kind=ERROR_KIND_RATE_LIMIT)
    wait = limit.get("retry_after_seconds")
    if isinstance(wait, int | float) and not isinstance(wait, bool) and 0 <= wait < math.inf:
        error.retry_after = float(wait)
    return error
