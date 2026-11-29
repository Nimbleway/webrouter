"""The query parameters that mark a URL as carrying a credential, for the MCP server's redaction.

Kept apart from :mod:`web_router.constants`, so that file stops growing; the
other ``MCP_REDACT_*`` tables are still there.
"""

from __future__ import annotations

MCP_REDACT_QUERY_PARAMS: frozenset[str] = frozenset(
    {
        "token",
        "apikey",
        "xapikey",
        "signingkey",
        "jwt",
        "key",
        "auth",
        "accesstoken",
        "authtoken",
        "sessiontoken",
        "refreshtoken",
        "idtoken",
        "clientsecret",
        "secret",
        "password",
        "passwd",
        "privatekey",
        "accesskey",
        "xamzsignature",
        "xamzsecuritytoken",
        "xgoogsignature",
        "signature",
        "sig",
    }
)
"""Query parameters, lowercased with ``_`` and ``-`` removed, that carry a credential inside a URL.

Matched whole, never by suffix: a ``pageToken`` or a ``csrf_token`` is not a
credential, and a URL is replaced whole.
"""

MCP_VENDOR_JOB_DOWNLOAD_ENDPOINT = "voygr.jobs.get"
MCP_VENDOR_JOB_DOWNLOAD_URL_PREFIX = "https://api.voygr.tech/v1/jobs/"
"""A completed call to this catalog endpoint returns downloadable artifacts in results.files[]."""
