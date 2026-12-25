"""The ``web-router-mcp`` console script: the MCP server, or the install line when its extra is missing.

It lives outside :mod:`web_router.mcp` because importing that package imports
the ``mcp`` SDK, so a missing SDK would fail before any code here could name
the fix. ``pip install "webrouter[all]"`` installs the server's extra; a narrower
install may not.

``--transport http`` serves streamable HTTP instead of stdio; see
:mod:`web_router.mcp.http_transport`.
"""

from __future__ import annotations

import argparse
import shlex
import sys
import warnings
from collections.abc import Sequence

from web_router.constants import EXTRA_MCP
from web_router.constants_mcp_http import (
    MCP_CLI_DESCRIPTION,
    MCP_CLI_HELP_HOST,
    MCP_CLI_HELP_PORT,
    MCP_HTTP_DEFAULT_HOST,
    MCP_HTTP_DEFAULT_PORT,
    MCP_HTTP_PORT_RANGE,
    MCP_MSG_HTTP_BAD_PORT,
    MCP_MSG_HTTP_STDIO_FLAGS,
    MCP_TRANSPORT_HTTP,
    MCP_TRANSPORT_STDIO,
    MCP_TRANSPORTS,
)
from web_router.constants_prefer import RENAMED_ROUTER_MESSAGES
from web_router.constants_providers import MCP_UVX_COMMAND, MSG_MCP_EXTRA_MISSING
from web_router.exceptions import ConfigurationError

# The console script's own name; ``webrouter mcp`` passes its name instead.
_PROG = "web-router-mcp"

# What the server imports that only its extra installs.
_MCP_EXTRA_MODULES = frozenset({"mcp", "mcp_types", "dotenv", "anyio", "uvicorn", "starlette"})


def _port(value: str) -> int:
    low, high = MCP_HTTP_PORT_RANGE
    if not value.isdigit() or not low <= int(value) <= high:
        raise argparse.ArgumentTypeError(MCP_MSG_HTTP_BAD_PORT.format(low=low, high=high, value=value))
    return int(value)


def _arguments(argv: Sequence[str] | None, prog: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=prog, description=MCP_CLI_DESCRIPTION)
    parser.add_argument("--transport", choices=MCP_TRANSPORTS, default=MCP_TRANSPORT_STDIO)
    parser.add_argument("--host", help=MCP_CLI_HELP_HOST.format(default=MCP_HTTP_DEFAULT_HOST))
    parser.add_argument("--port", type=_port, help=MCP_CLI_HELP_PORT.format(default=MCP_HTTP_DEFAULT_PORT))
    args = parser.parse_args(argv)
    if args.transport == MCP_TRANSPORT_STDIO and (args.host is not None or args.port is not None):
        parser.error(MCP_MSG_HTTP_STDIO_FLAGS)
    return args


class McpExtraMissingError(ConfigurationError):
    """The MCP server's extra is not installed; the message is the install line that fixes it."""


def main(argv: Sequence[str] | None = None) -> None:
    """Run the server; with its extra missing, print how to install it and exit with status 1."""
    try:
        serve(argv)
    except McpExtraMissingError as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1) from None


def serve(argv: Sequence[str] | None = None, prog: str = _PROG) -> None:
    """Run the server, raising :class:`McpExtraMissingError` when its extra is not installed.

    ``prog`` is the command name its usage line and argument errors show.
    """
    args = _arguments(argv, prog)
    if not sys.warnoptions:  # Python hides these unless told; the operator who set an old name reads only stderr
        warnings.filterwarnings("default", RENAMED_ROUTER_MESSAGES, DeprecationWarning)
    try:
        if args.transport == MCP_TRANSPORT_HTTP:
            from web_router.mcp.http_transport import main as serve_http
        else:
            from web_router.mcp.server import main as serve_stdio
    except ModuleNotFoundError as exc:
        top = (exc.name or "").split(".")[0]
        if top not in _MCP_EXTRA_MODULES:
            raise
        flags = shlex.join(sys.argv[1:] if argv is None else argv)  # the uvx line serves what the caller asked for
        command = f"{MCP_UVX_COMMAND} {flags}".rstrip()
        raise McpExtraMissingError(
            MSG_MCP_EXTRA_MISSING.format(what="The MCP server", module=top, extra=EXTRA_MCP, command=command)
        ) from None
    if args.transport == MCP_TRANSPORT_HTTP:
        serve_http(args.host or MCP_HTTP_DEFAULT_HOST, MCP_HTTP_DEFAULT_PORT if args.port is None else args.port)
    else:
        serve_stdio()
