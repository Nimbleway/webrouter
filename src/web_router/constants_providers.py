"""Messages about provider names and missing extras, apart from :mod:`web_router.constants` so it stops growing."""

from __future__ import annotations

from web_router.constants import INSTALL_EXTRA

MSG_PROVIDER_WRONG_METHOD = "Provider {name!r} does not serve this method. The providers that do: {available}."
"""A built-in provider asked for a method it has no backend for: ``brave`` for an extract, say."""

MSG_EXTRA_MISSING = "{what} needs the {module!r} package, which the {extra!r} extra installs: " + INSTALL_EXTRA + "."
"""A missing optional dependency, named with the install line that fixes it."""

HTTPX_MODULE = "httpx"
"""The HTTP client the REST-backed providers need, which every method extra installs."""

MCP_UVX_COMMAND = 'uvx --python ">=3.11" --from "webrouter[mcp]" web-router-mcp'
"""The command the MCP docs register with a client: it fetches the server with its extra, nothing to install."""

MSG_MCP_EXTRA_MISSING = MSG_EXTRA_MISSING + " Or run the server without installing it: " + MCP_UVX_COMMAND
"""The MCP server's missing extra: the install line, then the ``uvx`` command every MCP client config uses."""
