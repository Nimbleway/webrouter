"""The extra browser origins an HTTP server accepts, such as a browser extension's.

On the tokenless hosts the SDK answers 403 to a request whose ``Origin`` is not loopback, which is how a
web page is kept from driving the server. A browser extension sends its own origin, ``chrome-extension://<id>``
or ``moz-extension://<uuid>``, so it is turned away too. The operator may name such origins in
:data:`~web_router.constants_mcp_http.ENV_MCP_ALLOWED_ORIGINS`; a request from one of them passes the
``Origin`` check (never the ``Host`` check, nor the token), and gets the CORS headers a browser needs to read
the response.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from web_router.constants_mcp_http import (
    ENV_MCP_ALLOWED_ORIGINS,
    MCP_HTTP_CORS_EXPOSE,
    MCP_HTTP_CORS_HEADERS,
    MCP_HTTP_CORS_METHODS,
    MCP_HTTP_ORIGIN,
    MCP_HTTP_ORIGIN_WILDCARD,
    MCP_HTTP_WILDCARD_SCHEMES,
    MCP_MSG_HTTP_BAD_ORIGIN,
    MCP_MSG_HTTP_ORIGIN_USERINFO,
    MCP_MSG_HTTP_UNPARSABLE_ORIGIN,
    MCP_MSG_HTTP_WILD_ORIGIN,
)
from web_router.exceptions import ConfigurationError


def parse_origins(value: str | None) -> tuple[str, ...]:
    """The origins in ``value``, comma-separated, lowercased and without a trailing ``/``; blank is none.

    Raises:
        ConfigurationError: for an entry that is not an origin, or a wildcard outside an extension scheme.
    """
    return tuple(_origin(entry) for entry in (value or "").split(",") if entry.strip())


def _origin(entry: str) -> str:
    if "@" in entry:  # an origin has no '@'; one may be a user and password, so refuse it without echoing it
        raise ConfigurationError(MCP_MSG_HTTP_ORIGIN_USERINFO.format(env=ENV_MCP_ALLOWED_ORIGINS))
    origin = entry.strip().lower().rstrip("/")
    try:
        parts = urlsplit(origin)
        parts.port  # noqa: B018 -- read only to raise on a port that is not a number in range
    except ValueError:
        raise ConfigurationError(MCP_MSG_HTTP_UNPARSABLE_ORIGIN.format(env=ENV_MCP_ALLOWED_ORIGINS)) from None
    if MCP_HTTP_ORIGIN_WILDCARD in origin and not (
        parts.netloc == MCP_HTTP_ORIGIN_WILDCARD and parts.scheme in MCP_HTTP_WILDCARD_SCHEMES
    ):
        schemes = ", ".join(sorted(MCP_HTTP_WILDCARD_SCHEMES))
        raise ConfigurationError(
            MCP_MSG_HTTP_WILD_ORIGIN.format(env=ENV_MCP_ALLOWED_ORIGINS, schemes=schemes, value=entry)
        )
    if not (parts.scheme and parts.netloc) or parts.path or parts.query or parts.fragment:
        raise ConfigurationError(MCP_MSG_HTTP_BAD_ORIGIN.format(env=ENV_MCP_ALLOWED_ORIGINS, value=entry))
    return origin


def origin_pattern(origins: tuple[str, ...]) -> str:
    """One regex that matches exactly the given origins, ``scheme://*`` as any origin of that scheme."""
    wildcard = "://" + MCP_HTTP_ORIGIN_WILDCARD
    alternatives = (
        re.escape(origin.removesuffix(wildcard)) + "://[^/]+" if origin.endswith(wildcard) else re.escape(origin)
        for origin in origins
    )
    return "(?:" + "|".join(alternatives) + ")"


class AllowedOrigin:
    """ASGI middleware that hides an allowed ``Origin`` from the SDK's check, which then sees a same-origin request.

    The ``Host`` check still runs, so DNS rebinding stays guarded; any other origin reaches the SDK as sent.
    """

    def __init__(self, app: ASGIApp, pattern: str) -> None:
        self.app = app
        self._pattern = re.compile(pattern)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = scope.get("headers", [])
            # The first, as the SDK and the CORS middleware read it, so all three judge the same origin.
            origin = next((value for name, value in headers if name == MCP_HTTP_ORIGIN), None)
            if origin is not None and self._pattern.fullmatch(origin.decode("latin-1")):
                scope = {**scope, "headers": [(name, value) for name, value in headers if name != MCP_HTTP_ORIGIN]}
        await self.app(scope, receive, send)


def allow_origins(app: ASGIApp, origins: tuple[str, ...]) -> ASGIApp:
    """``app``, accepting requests from ``origins`` and answering them with CORS headers; as it is with none.

    Wrap it around the token check, if any: a browser's CORS preflight carries no token, and must be answered.
    """
    if not origins:
        return app
    pattern = origin_pattern(origins)
    return CORSMiddleware(
        AllowedOrigin(app, pattern),
        allow_origin_regex=pattern,
        allow_methods=MCP_HTTP_CORS_METHODS,
        allow_headers=MCP_HTTP_CORS_HEADERS,
        expose_headers=MCP_HTTP_CORS_EXPOSE,
    )
