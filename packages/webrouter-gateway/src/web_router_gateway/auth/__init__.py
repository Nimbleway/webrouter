"""Gateway keys: ``wrk_`` virtual keys on the data listener, ``wra_`` admin keys on the admin listener.

A ``wrm_`` member credential opens only ``/v1/me/keys``, on the data listener.

:func:`parse` checks a key's shape and checksum locally; :class:`KeyCache` keeps key rows for 30
seconds and drops them within a second of any key change; :class:`Authenticator` turns a header into
a :class:`Principal`; :class:`KeyAuthMiddleware` refuses a request before the application sees it.
"""

from __future__ import annotations

from web_router_gateway.auth.authenticate import Authenticator, Principal
from web_router_gateway.auth.cache import KeyCache
from web_router_gateway.auth.errors import AuthCode, AuthError
from web_router_gateway.auth.keys import NewKey, ParsedKey, Plane, generate, parse
from web_router_gateway.auth.middleware import KeyAuthMiddleware
from web_router_gateway.auth.records import KeyRecord, create_admin_key, create_virtual_key, rotate, set_off

__all__ = [
    "AuthCode",
    "AuthError",
    "Authenticator",
    "KeyAuthMiddleware",
    "KeyCache",
    "KeyRecord",
    "NewKey",
    "ParsedKey",
    "Plane",
    "Principal",
    "create_admin_key",
    "create_virtual_key",
    "generate",
    "parse",
    "rotate",
    "set_off",
]
