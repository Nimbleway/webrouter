"""The vendor names for what the package first called providers, re-exported by ``web_router``.

Each is the same object as its old name, so an ``except`` or an ``isinstance``
written with either catches both. ``Vendor`` is not here: the data API catalog
already uses it. Nor is ``VendorNotFoundError``, a base class of its own: it
catches ``ProviderNotFoundError`` and the catalog's ``DataApiNotFoundError``.
"""

from __future__ import annotations

from web_router.exceptions import NoAnswerProviderError as NoAnswerVendorError
from web_router.exceptions import ProviderError as VendorError
from web_router.exceptions import ProviderNotInstalledError as VendorNotInstalledError
from web_router.exceptions_typed import AllProvidersFailedError as AllVendorsFailedError
from web_router.types import Provider as VendorName

__all__ = [
    "AllVendorsFailedError",
    "NoAnswerVendorError",
    "VendorError",
    "VendorName",
    "VendorNotInstalledError",
]
