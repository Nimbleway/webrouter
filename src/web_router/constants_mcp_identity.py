"""The names and messages of the MCP server's per-request caller: who is calling, and what they may use.

Apart from ``constants_mcp_http.py`` so that file stays the command line's, and free of the ``mcp`` SDK.
"""

from __future__ import annotations

MCP_PRINCIPAL_LOCAL = "local"
"""The one caller a stdio server has: whoever started it, allowed every tool the server serves."""

MCP_PRINCIPAL_CONTEXT = "web_router_mcp_principal"
"""The context variable that holds the caller a tool runs for, read by the tools that run or report others."""

MCP_CALLER_KEYS_CONTEXT = "web_router_mcp_caller_keys"
"""The context variable that holds the keys a caller's router was given in code, masked like the server's."""

MCP_PRINCIPAL_SCOPE_KEY = "web_router.principal"
"""The ASGI scope key the caller resolved for one HTTP request is kept under, for that request's handlers."""

MCP_MSG_HTTP_NO_PRINCIPAL = "This request names no caller the server knows."

MCP_MSG_PRINCIPAL_MISSING = (
    "No caller was resolved for this request: serve the stateless app through build_stateless_app(), "
    "which resolves one for every HTTP request."
)

MCP_MSG_PRINCIPAL_LOAD_ENV = (
    "Refusing to serve several callers with load_env on: it changes the keys of the whole process, "
    "so one caller's call would change every other caller's keys. Set {env} to {off}."
)

MCP_MSG_PRINCIPAL_ENVIRONMENT = (
    "Refusing to serve several callers with a router that reads the server's environment: a backend a caller "
    "has no key for would run on the server's key. Build every router here with use_environment=False."
)

MCP_MSG_PRINCIPAL_CLOSED = "The server is shutting down and serves no new caller."

MCP_MSG_CALLER_BACKENDS = " It runs on backends that need no key and on any your keys reach: name one in `provider`."
"""Ends a caller's description of a tool that takes a backend; the server cannot list the caller's keys."""
