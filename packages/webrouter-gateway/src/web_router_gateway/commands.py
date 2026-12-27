"""The ``webrouter-gateway`` subcommands, one registry entry each.

Each command is a :class:`Command` in :data:`COMMANDS`; the parser and ``--help`` pick it up from there.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from dataclasses import dataclass

import yaml

from web_router_gateway.admin.command import HELP as ADMIN_HELP
from web_router_gateway.admin.command import configure as configure_admin
from web_router_gateway.admin.command import run_admin
from web_router_gateway.config import load_config
from web_router_gateway.secrets.command import configure_set, run_check, run_rotate, run_set
from web_router_gateway.secrets.constants import CHECK_HELP, ROTATE_HELP, SET_HELP
from web_router_gateway.server.constants import UP_HELP
from web_router_gateway.server.up import run_up
from web_router_gateway.storage.command import HELP as MIGRATE_HELP
from web_router_gateway.storage.command import run_migrate
from web_router_gateway.usage.command import HELP as TEAM_USAGE_HELP
from web_router_gateway.usage.command import configure as configure_team_usage
from web_router_gateway.usage.command import run_team_usage


@dataclass(frozen=True)
class Command:
    name: str
    help: str
    run: Callable[[argparse.Namespace], int]
    configure: Callable[[argparse.ArgumentParser], None] = lambda _parser: None


def export_config(args: argparse.Namespace) -> int:
    """Print the effective configuration as YAML; secrets stay references, so the output is safe to share."""
    loaded = load_config(args.config)
    document = loaded.config.model_dump(mode="json")
    sys.stdout.write(yaml.safe_dump(document, sort_keys=False, allow_unicode=True))
    return 0


COMMANDS: tuple[Command, ...] = (
    Command(
        name="export-config",
        help="Validate gateway.yaml and the WEB_ROUTER_GATEWAY_* variables, then print the effective "
        "configuration with secrets as references. It never reads the database: when budgets.timezone is null, "
        "`webrouter-gateway admin timezone` prints the time zone in use.",
        run=export_config,
    ),
    Command(name="migrate", help=MIGRATE_HELP, run=run_migrate),
    Command(name="team-usage", help=TEAM_USAGE_HELP, run=run_team_usage, configure=configure_team_usage),
    Command(name="set-credential", help=SET_HELP, run=run_set, configure=configure_set),
    Command(name="check-credentials", help=CHECK_HELP, run=run_check),
    Command(name="rotate-master-key", help=ROTATE_HELP, run=run_rotate),
    Command(name="up", help=UP_HELP, run=run_up),
    Command(name="admin", help=ADMIN_HELP, run=run_admin, configure=configure_admin),
)
