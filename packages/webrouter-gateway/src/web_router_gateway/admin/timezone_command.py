"""``webrouter-gateway admin timezone``: show or change the zone budget periods start in, from the host."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from sqlalchemy import Engine

from web_router_gateway.admin import operations
from web_router_gateway.admin.team_command import Adder
from web_router_gateway.audit.recorder import CLI, perform

ZONE_CHANGED = (
    "A period already running ends at its old end, or when the date moves on in the new time zone, whichever is later."
)


def configure(actions: Any, leaf: Adder) -> None:
    zone = leaf(actions, "timezone", "Show or change the time zone budget periods start in.", _timezone)
    zone.add_argument("zone", nargs="?", metavar="ZONE", help="an IANA name such as Europe/Berlin; omit it to show")


def _timezone(engine: Engine, args: argparse.Namespace, timezone: str | None) -> int:
    if args.zone is not None:
        perform(engine, CLI, "timezone.set", operations.set_timezone, args.zone, timezone)
        print(ZONE_CHANGED, file=sys.stderr)
    print(operations.timezone_in_use(engine, timezone))
    return 0
