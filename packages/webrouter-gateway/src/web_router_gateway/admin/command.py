"""``webrouter-gateway admin``: bootstrap the first admin key and manage named virtual keys from the host.

The CLI writes to the database directly, so it needs no admin key and works before any listener
runs: that is the protected local channel. A new secret goes to stdout once, on a line of its own,
and every other line to stderr, so ``KEY=$(webrouter-gateway admin keys create ci)`` keeps only the key.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine

from web_router_gateway.admin import operations, team_command
from web_router_gateway.admin.bodies import storable_values
from web_router_gateway.admin.bootstrap import DEFAULT_ACTOR, bootstrap, revoke, usable_admin_kids
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.admin.keys import DEFAULT_TEAM
from web_router_gateway.admin.views import usage_text
from web_router_gateway.budgets.periods import PERIODS
from web_router_gateway.config import load_config
from web_router_gateway.constants import PROG
from web_router_gateway.storage import GatewayStoreError, open_store

EXIT_REFUSED = 1
HELP = (
    "Create the first admin key, manage virtual keys, their budgets, teams and service accounts, "
    "and set the budget time zone."
)
MSG_LIMIT_NEEDS_PERIOD = "give --limit and --period together"
MSG_SETTING_NEEDS_LIMIT = "--soft and --hard apply to a budget limit: give --limit with them"
MSG_LIMIT_OR_CLEAR = "give either --limit or --clear"
ZONE_CHANGED = (
    "A period already running ends at its old end, or when the date moves on in the new time zone, whichever is later."
)
SHOWN_ONCE = "This is the only time the key is shown: store it now. Only its hash is kept."
STILL_USABLE = f"these admin keys still work: {{kids}}; revoke a lost one with `{PROG} admin revoke KEY_ID`"
Action = Callable[[Engine, argparse.Namespace, str | None], int]


def run_admin(args: argparse.Namespace) -> int:
    """Open the store, run the chosen action, and turn a refusal into a message and exit code 1."""
    action: Action = args.admin_action
    loaded = load_config(args.config)
    try:
        storable_values(value for name, value in vars(args).items() if name != "config")  # the file is read
        args.locked_teams = frozenset(team.id for team in loaded.config.teams)  # gateway.yaml's own
        with open_store(loaded.config) as store:
            return action(store.engine, args, loaded.config.budgets.timezone)
    except (AdminError, GatewayStoreError) as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return EXIT_REFUSED


def configure(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="admin_command", metavar="ACTION", required=True)
    boot = _leaf(actions, "bootstrap", "Mint the first admin (wra_) key and print it once.", _bootstrap)
    boot.add_argument("--actor", default=DEFAULT_ACTOR, help=f"who the key acts as (default: {DEFAULT_ACTOR})")
    boot.add_argument("--recover", action="store_true", help="mint another even though an admin key exists")
    gone = _leaf(actions, "revoke", "Revoke an admin key for good; it cannot be switched back on.", _revoke)
    gone.add_argument("kid", metavar="KEY_ID", help="the admin key's id, as bootstrap printed it")

    keys = actions.add_parser("keys", help="Manage named virtual (wrk_) keys.", allow_abbrev=False)
    verbs = keys.add_subparsers(dest="keys_command", metavar="ACTION", required=True)
    create = _named(verbs, "create", "Create a key and print its secret once.", _create)
    create.add_argument("--owner", help="who the key belongs to, for your records")
    create.add_argument("--service-account", help="the team's service account that holds the key, not a person")
    create.add_argument(
        "--allow-cidr", action="append", default=[], metavar="RANGE", help="only accept calls from this range (repeat)"
    )
    _budget_options(create, required=False)
    _named(verbs, "disable", "Stop a key working, within about a second.", _switch(enabled=False))
    _named(verbs, "enable", "Let a disabled key work again.", _switch(enabled=True))
    budget = _named(verbs, "budget", "Set or clear a key's budget for one period.", _budget)
    _budget_options(budget, required=True)
    budget.add_argument("--clear", action="store_true", help="remove the budget for --period")
    _named(verbs, "usage", "Show a key's state and what it has spent against each budget.", _usage)
    team_command.configure(actions, _leaf)

    zone = _leaf(actions, "timezone", "Show or change the time zone budget periods start in.", _timezone)
    zone.add_argument("zone", nargs="?", metavar="ZONE", help="an IANA name such as Europe/Berlin; omit it to show")


def _leaf(actions: Any, name: str, help_text: str, action: Action) -> argparse.ArgumentParser:
    leaf: argparse.ArgumentParser = actions.add_parser(name, help=help_text, description=help_text, allow_abbrev=False)
    leaf.set_defaults(admin_action=action)
    return leaf


def _named(verbs: Any, name: str, help_text: str, action: Action) -> argparse.ArgumentParser:
    leaf = _leaf(verbs, name, help_text, action)
    leaf.add_argument("name", help="the key's name, unique in its team")
    leaf.add_argument("--team", default=DEFAULT_TEAM, help=f"the key's team (default: {DEFAULT_TEAM})")
    leaf.add_argument("--json", action="store_true", help="print JSON instead of a text summary")
    return leaf


def _budget_options(parser: argparse.ArgumentParser, *, required: bool) -> None:
    parser.add_argument("--period", choices=PERIODS, required=required, help="the budget's period")
    parser.add_argument("--limit", metavar="USD", help="the most the key may spend in a period, in US dollars")
    setting = parser.add_mutually_exclusive_group()
    setting.add_argument("--soft", action="store_true", help="only report going over; never refuse a call")
    setting.add_argument("--hard", action="store_true", help="refuse calls past the limit (the default)")


def _setting(args: argparse.Namespace) -> bool | None:
    """``True`` for --hard, ``False`` for --soft, ``None`` when neither: a change then keeps the setting."""
    return True if args.hard else False if args.soft else None


def _bootstrap(engine: Engine, args: argparse.Namespace, _timezone: str | None) -> int:
    new = bootstrap(engine, actor=args.actor, recover=args.recover)
    print(f"created admin key {new.kid} for {args.actor}; it opens the admin listener only", file=sys.stderr)
    print(new.token)
    print(SHOWN_ONCE, file=sys.stderr)
    with engine.connect() as connection:
        others = [kid for kid in usable_admin_kids(connection) if kid != new.kid]
    if others:  # after --recover the lost key still works until it is revoked
        print(STILL_USABLE.format(kids=", ".join(others)), file=sys.stderr)
    return 0


def _revoke(engine: Engine, args: argparse.Namespace, _timezone: str | None) -> int:
    revoke(engine, args.kid)
    print(f"revoked admin key {args.kid}; it no longer opens the admin listener", file=sys.stderr)
    return 0


def _create(engine: Engine, args: argparse.Namespace, timezone: str | None) -> int:
    if (args.limit is None) != (args.period is None):
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_LIMIT_NEEDS_PERIOD)
    if _setting(args) is not None and args.limit is None:  # otherwise the key would be made with no budget
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_SETTING_NEEDS_LIMIT)
    limits = [] if args.limit is None else [operations.budget_spec(args.period, args.limit, hard=not args.soft)]
    token, view = operations.create(
        engine,
        args.name,
        limits=limits,
        allowed_cidrs=args.allow_cidr,
        timezone=timezone,
        team=args.team,
        locked=args.locked_teams,
        owner=args.owner,
        service_account=args.service_account,
    )
    if args.json:
        print(json.dumps({"key": token, **view}, indent=2))
    else:
        print(usage_text(view), file=sys.stderr)
        print(token)
    print(SHOWN_ONCE, file=sys.stderr)
    return 0


def _switch(*, enabled: bool) -> Action:
    def action(engine: Engine, args: argparse.Namespace, _timezone: str | None) -> int:
        view = operations.set_enabled(engine, args.name, enabled, args.team, args.locked_teams)
        state = "enabled" if view["enabled"] else "disabled"
        print(json.dumps(view, indent=2) if args.json else f"key {view['name']!r} (key id {view['kid']}) is {state}")
        return 0

    return action


def _budget(engine: Engine, args: argparse.Namespace, timezone: str | None) -> int:
    if args.clear == (args.limit is not None):
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_LIMIT_OR_CLEAR)
    if _setting(args) is not None and args.limit is None:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_SETTING_NEEDS_LIMIT)
    limit = None if args.clear else args.limit
    view = operations.set_budget(
        engine, args.name, args.period, limit, hard=_setting(args), timezone=timezone, team=args.team
    )
    return _show(view, args)


def _usage(engine: Engine, args: argparse.Namespace, timezone: str | None) -> int:
    return _show(operations.usage(engine, args.name, timezone=timezone, team=args.team), args)


def _show(view: dict[str, Any], args: argparse.Namespace) -> int:
    print(json.dumps(view, indent=2) if args.json else usage_text(view))
    return 0


def _timezone(engine: Engine, args: argparse.Namespace, timezone: str | None) -> int:
    if args.zone is not None:
        operations.set_timezone(engine, args.zone, timezone)
        print(ZONE_CHANGED, file=sys.stderr)
    print(operations.timezone_in_use(engine, timezone))
    return 0
