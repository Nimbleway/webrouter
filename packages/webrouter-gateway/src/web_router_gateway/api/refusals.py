"""Why no vendor could take a call, said so its caller can fix it: the option or vendor at fault, and what to do.

``details.fields`` names options and ``details.vendor`` a vendor, that one only when the caller named it and it is
a name the library knows; a value the caller sent is never echoed. ``details.reason`` says why a vendor cannot run.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

from web_router import WebRouterError
from web_router.exceptions import ProviderNotInstalledError, UnsupportedFormatError, UnsupportedParameterError
from web_router.registry import available_extract_providers, available_live_data_providers, available_providers
from web_router.registry_answer import available_answer_providers, every_provider_name
from web_router_gateway.api import constants as c
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.constants_providers import PROFILE_AUTO
from web_router_gateway.execution import Call
from web_router_gateway.execution.constants import LIVE_DATA
from web_router_gateway.execution.grants import backend

VENDORS: Mapping[str, Callable[[], list[str]]] = {
    "search": available_providers,
    "extract": available_extract_providers,
    "answer": available_answer_providers,
    LIVE_DATA: available_live_data_providers,
}
"""Each method, to every vendor the library can call for it, whether or not this Gateway holds its key."""


def unserved(error: WebRouterError, call: Call) -> ApiError:
    """The refusal of a ``call`` that ``error`` says no vendor can take, with its notes, such as a billed decision."""
    refused = _unserved(error, call)
    for note in getattr(error, "__notes__", ()):
        refused.add_note(note)
    return refused


def _unserved(error: WebRouterError, call: Call) -> ApiError:
    if isinstance(error, UnsupportedParameterError):
        return unsupported(error.parameters, call)
    if isinstance(error, UnsupportedFormatError):
        return unsupported([c.FORMAT_FIELD], call)
    vendor = backend(call.provider)
    if vendor == PROFILE_AUTO:
        return ApiError(ApiCode.NO_BACKEND_CONFIGURED, c.MSG_NO_VENDOR.format(method=call.method))
    if vendor not in every_provider_name():
        return vendor_refused(call, c.REASON_UNKNOWN_VENDOR, c.MSG_UNKNOWN_VENDOR)
    if vendor not in VENDORS[call.method]():
        return vendor_refused(call, c.REASON_METHOD_NOT_SERVED, c.MSG_METHOD_NOT_SERVED)
    if isinstance(error, ProviderNotInstalledError):
        return vendor_refused(call, c.REASON_NOT_INSTALLED, c.MSG_NOT_INSTALLED)
    return vendor_refused(call, c.REASON_NO_KEY, c.MSG_NO_KEY)


def unsupported(fields: list[str], call: Call) -> ApiError:
    names, vendor = ", ".join(fields), backend(call.provider)
    if vendor == PROFILE_AUTO:
        message = c.MSG_NO_VENDOR_TAKES.format(fields=names)
        return ApiError(ApiCode.UNSUPPORTED_PARAMETER, message, {"fields": fields})
    message = c.MSG_VENDOR_TAKES_NOT.format(vendor=vendor, fields=names)
    return ApiError(ApiCode.UNSUPPORTED_PARAMETER, message, {"fields": fields, c.VENDOR_FIELD: vendor})


def vendor_refused(call: Call, reason: str, message: str) -> ApiError:
    """The refusal of the vendor ``call`` names, for ``reason``; an unknown one is not named back."""
    vendor = backend(call.provider)
    details = {"fields": [c.VENDOR_FIELD], "reason": reason}
    if vendor in every_provider_name():
        details[c.VENDOR_FIELD] = vendor
    message = message.format(vendor=vendor, method=call.method) + c.MSG_NAME_ANOTHER
    if call.method != LIVE_DATA:  # which always needs a vendor named
        message += c.MSG_OR_NAME_NONE
    return ApiError(ApiCode.NO_BACKEND_CONFIGURED, message, details)


__all__ = ["unserved", "vendor_refused"]
