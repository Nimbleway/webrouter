"""``webrouter-gateway``: the Gateway's command line. Each subcommand comes from :mod:`.commands`."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from web_router_gateway._version import __version__
from web_router_gateway.commands import COMMANDS
from web_router_gateway.constants import ENV_CONFIG, PROG
from web_router_gateway.errors import GatewayConfigError

DESCRIPTION = "A self-hosted REST and MCP gateway in front of WebRouter."
EXIT_CONFIG = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=PROG, description=DESCRIPTION, allow_abbrev=False)
    parser.add_argument("--version", action="version", version=f"{PROG} {__version__}")
    parser.add_argument(
        "--config",
        metavar="PATH",
        default=None,
        help=f"gateway.yaml to load (default: ${ENV_CONFIG}, else none: defaults and the environment only)",
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)
    for command in COMMANDS:
        sub = commands.add_parser(command.name, help=command.help, description=command.help, allow_abbrev=False)
        command.configure(sub)
        sub.set_defaults(run=command.run)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        code: int = args.run(args)
    except GatewayConfigError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    return code
