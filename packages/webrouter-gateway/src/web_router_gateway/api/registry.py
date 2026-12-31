"""The Gateway's error registry: every code any transport answers with, its HTTP status and whether it is retryable.

Authentication, the paid-call pipeline and retry claims each keep their own codes and messages; this module joins them
with the REST layer's own into one table, :data:`ERRORS`, and turns any exception a call raised into a
:class:`Failure`: a status, a code, a fixed message, details and headers. A transport renders a ``Failure`` in its own
framing; REST sends ``{"error": {"code", "message", "request_id", "details"}}``. An exception the registry does not know
becomes ``internal_error``, so no message a library or a vendor wrote ever reaches a caller.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from web_router import InvalidParameterError
from web_router.exceptions import (
    ConfigurationError,
    ProviderNotFoundError,
    ProviderNotInstalledError,
    UnsupportedFormatError,
    UnsupportedParameterError,
)
from web_router.exceptions_live_data import LiveDataSourceNotFoundError
from web_router_gateway.api import constants as c
from web_router_gateway.auth import AuthCode, AuthError
from web_router_gateway.auth import errors as auth_errors
from web_router_gateway.errors import error_body
from web_router_gateway.execution import ExecutionError
from web_router_gateway.execution import errors as execution_errors
from web_router_gateway.execution.constants import DECISION_BILLED, UNSUPPORTED_ERRORS
from web_router_gateway.limits import LimitError
from web_router_gateway.limits import errors as limit_errors
from web_router_gateway.requests import ClaimError
from web_router_gateway.requests import errors as claim_errors

log = logging.getLogger(__name__)


class ApiCode(StrEnum):
    INVALID_REQUEST = "invalid_request"
    UNSUPPORTED_PARAMETER = "unsupported_parameter"
    PRIVATE_ADDRESS_DENIED = "private_address_denied"
    NO_BACKEND_CONFIGURED = "no_backend_configured"
    ROUTE_NOT_FOUND = "route_not_found"
    HTTP_METHOD_NOT_SUPPORTED = "http_method_not_supported"
    INTERNAL_ERROR = "internal_error"
    GATEWAY_STOPPING = "gateway_stopping"


API_STATUS = {
    ApiCode.INVALID_REQUEST: 400,
    ApiCode.UNSUPPORTED_PARAMETER: 400,
    ApiCode.PRIVATE_ADDRESS_DENIED: 403,
    ApiCode.NO_BACKEND_CONFIGURED: 422,
    ApiCode.ROUTE_NOT_FOUND: 404,
    ApiCode.HTTP_METHOD_NOT_SUPPORTED: 405,
    ApiCode.INTERNAL_ERROR: 500,
    ApiCode.GATEWAY_STOPPING: 503,
}


@dataclass(frozen=True)
class ErrorSpec:
    status: int
    retryable: bool


def _registry() -> Mapping[str, ErrorSpec]:
    """Every code once; a code two sources share must agree on its status, or the Gateway does not start."""
    rows: list[tuple[str, int, bool]] = [
        *((code.value, status, code is AuthCode.NOT_READY) for code, status in auth_errors.STATUS.items()),
        *((code.value, s, code in execution_errors.RETRYABLE) for code, s in execution_errors.STATUS.items()),
        *((code.value, s, code in claim_errors.RETRY_AFTER) for code, s in claim_errors.STATUS.items()),
        *((code.value, limit_errors.STATUS, True) for code in limit_errors.LimitCode),
        *((code.value, status, False) for code, status in API_STATUS.items()),
    ]
    table: dict[str, ErrorSpec] = {}
    for code, status, retryable in rows:
        spec = ErrorSpec(status, retryable)
        if table.setdefault(code, spec) != spec:
            raise RuntimeError(f"error code {code!r} is registered twice with different statuses")
    return MappingProxyType(table)


ERRORS: Mapping[str, ErrorSpec] = _registry()
"""Every error code the Gateway answers with, to its status and retryability."""


class ApiError(Exception):
    """A refusal of the REST layer itself, with a fixed message and optional, caller-safe details."""

    def __init__(self, code: ApiCode, message: str, details: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details or {})


@dataclass(frozen=True)
class Failure:
    """One refusal, ready for any transport to render. ``retryable`` defaults to the registry's word for ``code``."""

    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    retry_after: int | None = None
    retryable: bool | None = None

    @property
    def status(self) -> int:
        return ERRORS[self.code].status

    @property
    def may_retry(self) -> bool:
        return ERRORS[self.code].retryable if self.retryable is None else self.retryable

    def body(self, request_id: str) -> dict[str, object]:
        details = {**self.details, "retryable": True} if self.may_retry else dict(self.details)
        return error_body(self.code, self.message, request_id, details)

    def headers(self) -> dict[str, str]:
        if not self.may_retry:
            return {}
        return {c.HEADER_RETRY_AFTER: str(self.retry_after or c.DEFAULT_RETRY_AFTER_SECONDS)}


_NOT_CONFIGURED = (ConfigurationError, ProviderNotFoundError, ProviderNotInstalledError)
UNSERVED = (UnsupportedParameterError, UnsupportedFormatError, *_NOT_CONFIGURED)
"""What the library raises when no vendor can take a call as asked; ``refusals.unserved`` says why, given the call."""


def failure_of(error: BaseException) -> Failure:
    """The :class:`Failure` a transport answers ``error`` with; a request billed for its routing decision says so."""
    failure = _failure(error)
    if DECISION_BILLED not in getattr(error, "__notes__", ()):
        return failure
    return replace(failure, message=f"{failure.message}; {DECISION_BILLED}", retry_after=None, retryable=False)


def _failure(error: BaseException) -> Failure:
    if isinstance(error, ApiError):
        return Failure(error.code.value, error.message, error.details)
    if isinstance(error, ExecutionError):  # one refused after an attempt was sent is not retryable, whatever its code
        retryable = None if error.retryable else False
        details = {"fields": list(error.fields)} if error.fields else {}
        return Failure(error.code.value, error.message, details, _retry_after(error), retryable)
    if isinstance(error, AuthError):
        return Failure(error.code.value, error.message)
    if isinstance(error, LimitError):
        return Failure(error.code.value, error.message, error.details, retry_after=error.retry_after)
    if isinstance(error, ClaimError):
        return _claim(error)
    if isinstance(error, UNSUPPORTED_ERRORS):
        return Failure(ApiCode.UNSUPPORTED_PARAMETER.value, c.MSG_BACKEND_UNSUPPORTED)
    if isinstance(error, LiveDataSourceNotFoundError):
        return Failure(ApiCode.INVALID_REQUEST.value, c.MSG_UNKNOWN_SOURCE)
    if isinstance(error, InvalidParameterError):  # a pinned mode or method prefix, or a field past a backend's limit
        return Failure(ApiCode.INVALID_REQUEST.value, c.MSG_BAD_VALUE)
    if isinstance(error, _NOT_CONFIGURED):
        return Failure(ApiCode.NO_BACKEND_CONFIGURED.value, c.MSG_NO_BACKEND)
    # Only the type: a message can quote a fetched URL, whose signed query is a credential.
    log.error("unexpected %s serving a request", type(error).__name__)
    return Failure(ApiCode.INTERNAL_ERROR.value, c.MSG_INTERNAL)


def _claim(error: ClaimError) -> Failure:
    """A claim refusal, with the original request's ID; one the claim marks final keeps no Retry-After."""
    details: dict[str, Any] = dict(error.body("")["error"]["details"])  # type: ignore[index]
    return Failure(error.code.value, error.message, details, retryable=None if error.retryable else False)


def _retry_after(error: ExecutionError) -> int | None:
    value = error.headers.get(c.HEADER_RETRY_AFTER)
    return int(value) if value else None


__all__ = ["API_STATUS", "ERRORS", "ApiCode", "ApiError", "ErrorSpec", "Failure", "failure_of"]
