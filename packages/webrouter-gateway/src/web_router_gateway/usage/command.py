"""``webrouter-gateway team-usage``: bring the daily totals up to date, then print one team's days as CSV."""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import date

from sqlalchemy.exc import DBAPIError

from web_router_gateway.budgets.money import MICROS_PER_DOLLAR
from web_router_gateway.config import load_config
from web_router_gateway.constants import PROG
from web_router_gateway.storage import GatewayStoreError, open_store
from web_router_gateway.storage.command import EXIT_STORE
from web_router_gateway.storage.models.usage import UNRECORDED
from web_router_gateway.storage.store import driver_reason
from web_router_gateway.usage.reads import usage_of
from web_router_gateway.usage.rollup import DEFAULT_BATCH, catch_up

HELP = (
    "Print a team's charges and spend per UTC day as CSV, "
    "by key owner or service account, vendor, method and outcome. "
    "The vendor is the backend that answered or, for a failed charge, the one tried; "
    "it is blank when a failed charge covers several, was recovered and then settled late, or recorded none. "
    "On SQLite, stop the Gateway first: one process owns the database."
)
COLUMNS = (
    "day",
    "owner",
    "service_account",
    "vendor",
    "method",
    "outcome",
    "charges",
    "spent_usd",
    "assumed_charges",
    "assumed_usd",
)
MSG_READ_FAILED = "cannot read usage from the database: {reason}"
MSG_NO_TEAM_RECORDED = "not in any team's usage: {charges} charge(s), {spent} USD settled and {assumed} USD unconfirmed"
MSG_NO_ROWS = "no usage recorded for team {team!r} from {first} to {last}"
MSG_REVERSED = "--from {first} is after --to {last}"
EXIT_USAGE = 2
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r", "\n")
"""What makes a spreadsheet run a cell as a formula."""


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("team", help="the team's id")
    for flag, dest, which in (("--from", "first", "first"), ("--to", "last", "last")):
        help_text = f"the {which} day to include"
        parser.add_argument(flag, dest=dest, type=date.fromisoformat, required=True, metavar="DATE", help=help_text)


def run_team_usage(args: argparse.Namespace) -> int:
    """Print the team's rows to stdout, and what no team was recorded for to stderr."""
    if args.first > args.last:
        print(f"{PROG}: {MSG_REVERSED.format(first=args.first, last=args.last)}", file=sys.stderr)
        return EXIT_USAGE
    try:
        with open_store(load_config(args.config).config) as store, store.engine.connect() as connection:
            catch_up(connection, DEFAULT_BATCH)
            rows = usage_of(connection, args.team, args.first, args.last)
            nobodys = usage_of(connection, UNRECORDED, args.first, args.last)
    except GatewayStoreError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return EXIT_STORE
    except DBAPIError as exc:  # the database failed after it was opened; the exception itself holds the SQL
        print(f"{PROG}: {MSG_READ_FAILED.format(reason=driver_reason(exc))}", file=sys.stderr)
        return EXIT_STORE
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(COLUMNS)
    for row in rows:
        labels = (row.day, _as_text(row.owner), row.service_account, row.vendor, row.method, row.outcome)
        out.writerow((*labels, row.charges, _usd(row.spent_micros), row.assumed_charges, _usd(row.assumed_micros)))
    if not rows:
        print(f"{PROG}: {MSG_NO_ROWS.format(team=args.team, first=args.first, last=args.last)}", file=sys.stderr)
    if charges := sum(row.charges for row in nobodys):
        spent, assumed = _usd(sum(r.spent_micros for r in nobodys)), _usd(sum(r.assumed_micros for r in nobodys))
        print(f"{PROG}: {MSG_NO_TEAM_RECORDED.format(charges=charges, spent=spent, assumed=assumed)}", file=sys.stderr)
    return 0


def _as_text(owner: str | None) -> str | None:
    """The owner, the one column that holds free text, with a ``'`` in front of what would run as a formula."""
    return f"'{owner}" if owner and owner.startswith(FORMULA_STARTS) else owner


def _usd(micros: int) -> str:
    return f"{micros / MICROS_PER_DOLLAR:.6f}"
