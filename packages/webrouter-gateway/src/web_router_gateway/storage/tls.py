"""libpq's ``sslmode`` on a PostgreSQL URL, for pg8000, which takes an SSL context instead.

Managed PostgreSQL services hand out URLs ending in ``?sslmode=require``; pg8000 would reject the
parameter. The modes that cannot be expressed as one context (``allow``, ``prefer``) are refused
rather than quietly downgraded.
"""

from __future__ import annotations

import ssl
from typing import Any

from sqlalchemy.engine import URL

from web_router_gateway.storage.errors import GatewayStoreError

MSG_SSLMODE = (
    "database.url sets sslmode={mode!r}; the Gateway supports sslmode=disable, require, verify-ca and verify-full"
)
_MODES = frozenset({"disable", "require", "verify-ca", "verify-full"})


def postgres_connect_args(url: URL) -> tuple[URL, dict[str, Any]]:
    """``url`` without ``sslmode``, and the pg8000 arguments that apply it."""
    mode = url.query.get("sslmode")
    if mode is None:
        return url, {}
    if not isinstance(mode, str) or mode not in _MODES:
        raise GatewayStoreError(MSG_SSLMODE.format(mode=mode))
    url = url.difference_update_query(["sslmode"])
    if mode == "disable":
        return url, {}
    context = ssl.create_default_context()
    if mode != "verify-full":
        context.check_hostname = False
    if mode == "require":
        context.verify_mode = ssl.CERT_NONE  # libpq's require encrypts without checking the certificate
    return url, {"ssl_context": context}
