"""``webrouter-gateway admin teams`` and ``admin service-accounts``: the team routes' operations, from the host.

Each prints what it changed as JSON on stdout, the same team objects the admin REST API returns, or nothing when
there is nothing to show. A new member credential goes there alone, its terms on stderr. Teams set in gateway.yaml
are locked: they are created and deleted there, not here.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine

from web_router_gateway.admin import members, service_accounts, teams
from web_router_gateway.admin.views import SHOWN_ONCE
from web_router_gateway.audit.recorder import CLI, perform
from web_router_gateway.budgets.periods import PERIODS

Work = Callable[..., Any]
Adder = Callable[..., argparse.ArgumentParser]


def configure(actions: Any, leaf: Adder) -> None:
    """Add the two command groups under ``admin``; ``leaf(verbs, name, help, action)`` adds one command."""
    group = actions.add_parser("teams", help="Manage teams and their members.", allow_abbrev=False)
    verbs = group.add_subparsers(dest="teams_command", metavar="ACTION", required=True)
    _args(leaf(verbs, "create", "Create a team.", _run(teams.create_team, "team.create")), "team")
    leaf(verbs, "list", "List the teams, gateway.yaml's included.", _run(teams.list_teams))
    _args(leaf(verbs, "show", "Show a team and its members.", _run(teams.read_team)), "team")
    delete = _run(teams.delete_team, "team.delete")
    _args(leaf(verbs, "delete", "Delete a team with no enabled key or live service account.", delete), "team")
    _args(leaf(verbs, "add-member", "Add a member to a team.", _run(teams.add_member, "member.add")), "team", "member")
    _args(
        leaf(verbs, "remove-member", "Remove a member from a team.", _run(teams.remove_member, "member.remove")),
        "team",
        "member",
    )
    _credential_verbs(verbs, leaf)

    group = actions.add_parser("service-accounts", help="Manage teams' service accounts.", allow_abbrev=False)
    verbs = group.add_subparsers(dest="accounts_command", metavar="ACTION", required=True)
    create = _run(service_accounts.create, "service_account.create")
    _args(leaf(verbs, "create", "Create a service account in a team.", create), "team", "name")
    _args(leaf(verbs, "list", "List a team's service accounts.", _run(service_accounts.list_in)), "team")
    revoke = _run(service_accounts.revoke, "service_account.revoke")
    _args(leaf(verbs, "revoke", "Revoke a service account and disable its keys.", revoke), "team", "name")


def _credential_verbs(verbs: Any, leaf: Adder) -> None:
    issue = leaf(verbs, "issue-credential", "Give a member a new credential and print it once.", _issue)
    _args(issue, "team", "member")
    issue.add_argument("--period", choices=PERIODS, required=True, help="the period of the budget their keys share")
    issue.add_argument("--limit", metavar="USD", required=True, help="the most those keys may spend in a period")
    issue.add_argument("--max-keys", type=int, default=members.DEFAULT_KEYS, help="enabled keys (default: %(default)s)")
    issue.add_argument(
        "--expires-in-days", type=int, default=members.DEFAULT_DAYS, help="days it works (default: %(default)s)"
    )
    revoke = _run(members.revoke, "member_credential.revoke")
    _args(leaf(verbs, "revoke-credential", "Revoke a member's credential; their keys stay.", revoke), "team", "member")


def _issue(engine: Engine, args: argparse.Namespace, _timezone: str) -> int:
    token, terms = perform(
        engine,
        CLI,
        "member_credential.issue",
        members.issue,
        args.team,
        args.member,
        period=args.period,
        limit_usd=args.limit,
        max_keys=args.max_keys,
        days=args.expires_in_days,
        locked=args.locked_teams,
    )
    print(json.dumps(terms, indent=2), file=sys.stderr)
    print(token)
    print(SHOWN_ONCE, file=sys.stderr)
    return 0


def _args(parser: argparse.ArgumentParser, *names: str) -> None:
    parser.set_defaults(positionals=names)
    for name in names:
        parser.add_argument(name, help=f"the {name}")


def _run(work: Work, action_name: str | None = None) -> Callable[[Engine, argparse.Namespace, str], int]:
    def action(engine: Engine, args: argparse.Namespace, _timezone: str) -> int:
        values = [getattr(args, name) for name in getattr(args, "positionals", ())]
        if action_name is None:  # a read
            shown = work(engine, *values, args.locked_teams)
        else:
            shown = perform(engine, CLI, action_name, work, *values, args.locked_teams)
        if shown is not None:
            print(json.dumps(shown, indent=2, default=str))
        return 0

    return action
