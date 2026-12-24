"""The ``webrouter`` command line: every router method as a subcommand that prints JSON.

For agents and scripts that run shell commands rather than speak MCP. Each
subcommand calls the public method a library caller would, so it validates,
routes and fails exactly as the library does::

    $ webrouter search "rust async runtimes" -n 5
    $ webrouter extract https://example.com --format markdown
    $ webrouter providers

stdout carries one JSON object, the response; an error leaves stdout empty and
prints ``{"error": {"type", "message"}}`` on stderr, with an exit status that
says whether the call failed, was refused, or this machine is not set up for it.
Keys come from the environment only, as everywhere else in the library.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence

from web_router.cli.commands import HANDLERS
from web_router.cli.output import to_json, write_error
from web_router.cli.parser import UsageError, build_parser
from web_router.client import WebRouter
from web_router.constants_cli import CLI_MCP_COMMAND, CLI_PROG, EXIT_OK
from web_router.exceptions import ConfigurationError

__all__ = ["main", "run"]


def run(argv: Sequence[str] | None = None) -> int:
    """Run one command line and return its exit status; :func:`main` is this plus ``sys.exit``."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == [CLI_MCP_COMMAND]:
        # The MCP server speaks its own protocol on stdout, so only a setup failure gets the JSON envelope (stderr).
        from web_router.mcp_cli import serve

        try:
            serve(argv[1:], prog=f"{CLI_PROG} {CLI_MCP_COMMAND}")
        except ConfigurationError as exc:  # a missing extra or a bad server setting, raised before it serves
            return write_error(exc, sys.stderr)
        return EXIT_OK
    try:
        args = build_parser().parse_args(argv)
    except UsageError as exc:
        return write_error(exc, sys.stderr)
    # Only the commands a cache serves have the flag; the rest never open the file or server WEB_ROUTER_CACHE names.
    uncached = getattr(args, "no_cache", True)
    try:
        with WebRouter(cache=None) if uncached else WebRouter() as router:  # one that fails to open is enveloped too
            response = HANDLERS[args.command](router, args)
    except (Exception, KeyboardInterrupt) as exc:  # every failure, Ctrl-C too, is the JSON envelope, never a traceback
        return write_error(exc, sys.stderr)
    try:
        print(to_json(response, raw=args.raw, pretty=args.pretty), flush=True)
    except BrokenPipeError:
        # A reader that stopped early (`| head`) is not an error; point stdout at devnull so exit's flush is quiet.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return EXIT_OK


def main() -> None:
    """The ``webrouter`` console script."""
    sys.exit(run())
