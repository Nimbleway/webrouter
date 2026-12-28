"""The errors a call to a WebRouter Gateway raises.

Listed in the tree of :mod:`web_router.exceptions`, which does not import it. A client timeout is a
:class:`~web_router.DeadlineExceededError`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from web_router.constants_gateway import GATEWAY_VENDOR_ERROR, MSG_GATEWAY_REQUEST_ID
from web_router.exceptions import ConfigurationError, ProviderError, WebRouterError
from web_router.types_errors import ERROR_KIND_UPSTREAM


class GatewayError(WebRouterError):
    """The Gateway refused the call, could not be reached, or answered with something this library cannot read.

    :attr:`code` is the Gateway's own error code, such as ``invalid_key`` or ``budget_exceeded``, or one of this
    library's: ``unreachable`` (nothing was sent), ``connection_lost`` or ``unreadable_answer``.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int | None = None,
        request_id: str | None = None,
        retryable: bool = False,
        retry_after: float | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        suffix = MSG_GATEWAY_REQUEST_ID.format(request_id=request_id) if request_id else ""
        super().__init__(f"[{code}] {message}{suffix}")
        self.code = code
        self.status_code = status_code
        self.request_id = request_id
        """The Gateway's ID for the call, to find it in the Gateway's records; ``None`` when it never answered."""
        self.retryable = retryable
        """Whether the Gateway said to send the call again, or it was never sent."""
        self.retry_after = retry_after
        self.details = dict(details or {})


class NotInGatewayModeError(ConfigurationError, AttributeError):
    """A name a router in Gateway mode does not have: an ``AttributeError`` too, so ``hasattr`` answers ``False``."""


class GatewayVendorError(ProviderError):
    """Every vendor the Gateway tried failed; ``provider`` is the one the call asked for, ``auto`` included."""

    def __init__(self, provider: str, message: str, *, status_code: int, request_id: str | None) -> None:
        suffix = MSG_GATEWAY_REQUEST_ID.format(request_id=request_id) if request_id else ""
        super().__init__(provider, message + suffix, kind=ERROR_KIND_UPSTREAM)
        self.code = GATEWAY_VENDOR_ERROR
        self.status_code = status_code
        self.request_id = request_id
        """The Gateway's ID for the call, to find it in the Gateway's records."""
        self.retryable = False  # the Gateway already tried its vendors, and those attempts may have been billed
