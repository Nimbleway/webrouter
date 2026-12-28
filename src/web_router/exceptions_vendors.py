"""The errors a data API call raises: an unknown vendor or endpoint, and a write that was not allowed.

Kept out of :mod:`web_router.exceptions`, which is at its size limit, as
:mod:`web_router.exceptions_budget` is; both import it, never the reverse.
"""

from __future__ import annotations

from web_router.exceptions import VendorNotFoundError as VendorNotFoundError  # re-exported: it was defined here
from web_router.exceptions import WebRouterError


class DataApiNotFoundError(VendorNotFoundError):
    """A data API call named a vendor or an endpoint the catalog does not hold.

    Its own class beside :class:`~web_router.ProviderNotFoundError`, which is a
    backend of a method: the message lists what the catalog does hold.
    """


class VendorWriteRefusedError(WebRouterError):
    """A vendor call would change data on the vendor's side, and was not allowed to.

    Raised before anything is sent. A read never raises it; a catalog endpoint
    marked ``write``, or a raw request with a method other than GET, HEAD or
    OPTIONS, does until the call passes ``allow_writes=True``.
    """

    def __init__(self, vendor: str, target: str, message: str) -> None:
        self.vendor = vendor
        self.target = target
        super().__init__(message)
