"""The MCP server's HTTP transport constants: the command-line choices, the bind defaults and the token.

Apart from ``constants.py`` so that file stops growing, and free of the ``mcp`` SDK so the console script can
read them before it knows the SDK is installed.
"""

from __future__ import annotations

MCP_TRANSPORT_STDIO = "stdio"
MCP_TRANSPORT_HTTP = "http"
MCP_TRANSPORTS = (MCP_TRANSPORT_STDIO, MCP_TRANSPORT_HTTP)

MCP_HTTP_DEFAULT_HOST = "127.0.0.1"
"""Loopback, so a server started without ``--host`` is reachable from this machine only."""

MCP_HTTP_DEFAULT_PORT = 8000
MCP_HTTP_PATH = "/mcp"
MCP_HTTP_TOKENLESS_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
"""The hosts the SDK guards with its Host/Origin check, exactly as written, so the only ones without a token."""

ENV_MCP_TOKEN = "WEB_ROUTER_MCP_TOKEN"
"""The bearer token every HTTP request must carry; required to listen anywhere but the tokenless hosts."""

ENV_MCP_ALLOWED_ORIGINS = "WEB_ROUTER_MCP_ALLOWED_ORIGINS"
"""Extra browser origins the server accepts, comma-separated, such as a browser extension's; none by default."""

MCP_HTTP_WILDCARD_SCHEMES = frozenset({"chrome-extension", "moz-extension", "safari-web-extension"})
"""The schemes an allowed origin may name with ``://*``: an extension, never a web page, has these origins."""

MCP_HTTP_ORIGIN_WILDCARD = "*"
MCP_HTTP_CORS_METHODS = ("GET", "POST", "DELETE")
MCP_HTTP_CORS_HEADERS = ("*",)
MCP_HTTP_CORS_EXPOSE = ("mcp-session-id",)
"""The response header a browser client must read to keep its session; CORS hides it unless named."""
MCP_HTTP_ORIGIN = b"origin"

MCP_HTTP_BEARER = "bearer"
MCP_HTTP_AUTHORIZATION = b"authorization"
MCP_HTTP_CHALLENGE = {"WWW-Authenticate": "Bearer"}

MCP_HTTP_SHUTDOWN_GRACE = 5
"""Seconds open requests and streams get to finish on shutdown before the browsers and providers are closed."""

MCP_HTTP_PORT_RANGE = (1, 65535)

MCP_MSG_HTTP_NEEDS_TOKEN = (
    "Refusing to listen on {host} without a token: anyone who can reach that address could spend your keys. "
    "Set {env} to a long random secret, and have clients send it as 'Authorization: Bearer <token>'. "
    "Only 127.0.0.1, ::1 and localhost, written exactly so, may run without one."
)

MCP_MSG_HTTP_ORIGIN_USERINFO = (
    "{env} takes origins, which carry no user name or password; the entry with an '@' is not shown here."
)

MCP_MSG_HTTP_UNPARSABLE_ORIGIN = (
    "{env} holds an entry that does not parse as a URL; it is not shown here, in case it carries a secret."
)

MCP_MSG_HTTP_BAD_ORIGIN = (
    "{env} takes origins such as chrome-extension://<id> or https://app.example, comma-separated, not {value!r}."
)

MCP_MSG_HTTP_WILD_ORIGIN = (
    "{env} may use '://*' only for an extension scheme ({schemes}), not {value!r}: "
    "any web page could then drive the server."
)

MCP_MSG_HTTP_UNAUTHORIZED = "Missing or wrong bearer token."

MCP_MSG_HTTP_BAD_PORT = "--port takes a number from {low} to {high}, not {value!r}."

MCP_MSG_HTTP_STDIO_FLAGS = "--host and --port apply to --transport http only."

MCP_CLI_DESCRIPTION = "Run the web-router MCP server over stdio (the default) or streamable HTTP."
MCP_CLI_HELP_HOST = "HTTP bind address (default {default})"
MCP_CLI_HELP_PORT = "HTTP port (default {default})"
