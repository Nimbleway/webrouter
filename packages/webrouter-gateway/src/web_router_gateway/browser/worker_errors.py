"""What a browser worker's error answer means to the caller of the library's session."""

from __future__ import annotations

import json
from typing import NoReturn

from web_router.exceptions import (
    BrowserActionError,
    BrowserActionTimeoutError,
    ElementNotFoundError,
    NavigationError,
    PageClosedError,
    StaleElementError,
    WebRouterError,
)
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.browser import constants as c
from web_router_gateway.browser_worker.constants import (
    ERROR_BAD_REQUEST,
    ERROR_NOT_IN_CONTROL,
    ERROR_REFUSED,
    ERROR_TAKEOVER_REFUSED,
)
from web_router_gateway.config.schema_browser import WORKERS

_KINDS = (
    BrowserActionError,
    BrowserActionTimeoutError,
    ElementNotFoundError,
    NavigationError,
    PageClosedError,
    StaleElementError,
)
_FAILURES: dict[str, type[BrowserActionError]] = {kind.__name__: kind for kind in _KINDS}


def said(answer: bytes) -> tuple[str, str]:
    """The type and detail of a worker's error; blank when it is not one."""
    if len(answer) > c.MAX_WORKER_ERROR_ANSWER:
        return "", ""
    try:
        error = json.loads(answer)["error"]
        return str(error["type"]), str(error["detail"])[: c.MAX_WORKER_ERROR]
    except (ValueError, KeyError, TypeError, RecursionError):
        return "", ""


def fail(answer: bytes, session_id: str, action: str) -> NoReturn:
    """Raise what ``answer``, the error ``action`` met, means."""
    error, detail = said(answer)
    if error == ERROR_NOT_IN_CONTROL:
        raise ApiError(ApiCode.PERSON_IN_CONTROL, c.MSG_NOT_IN_CONTROL)
    if error == ERROR_TAKEOVER_REFUSED:
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_TAKEOVER_REFUSED)
    if error == ERROR_REFUSED:
        raise WebRouterError(c.MSG_ADDRESS_REFUSED.format(tool=f"browser_{action}", reason=detail))
    if error == ERROR_BAD_REQUEST:
        raise ValueError(detail)
    if error in _FAILURES:
        raise _FAILURES[error](WORKERS, session_id, action, detail)
    raise PageClosedError(WORKERS, session_id, action, c.MSG_WORKER_LOST)  # it restarted, or is no worker
