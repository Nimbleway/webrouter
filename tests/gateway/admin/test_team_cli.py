"""``admin teams`` and ``admin service-accounts`` on the host: the same answers as the REST routes."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from tests.gateway.admin.audit_rows import audit_rows
from tests.gateway.admin.conftest import Cli
from tests.gateway.admin.test_cli import _authenticate

from web_router_gateway.admin.command import EXIT_REFUSED
from web_router_gateway.admin.views import SHOWN_ONCE
from web_router_gateway.auth import AuthCode, Plane


def test_an_operator_runs_a_team_from_the_cli(cli: Cli) -> None:
    assert cli("admin", "teams", "create", "growth")[0] == 0
    assert cli("admin", "teams", "add-member", "growth", "ana")[0] == 0
    assert cli("admin", "service-accounts", "create", "growth", "ci-bot")[0] == 0
    code, out, _ = cli("admin", "keys", "create", "deploy", "--team", "growth", "--service-account", "ci-bot")
    assert code == 0 and out.strip().startswith("wrk_")
    listed = json.loads(cli("admin", "service-accounts", "list", "growth")[1])
    assert listed == [{"team": "growth", "name": "ci-bot", "revoked": False}]
    refused = cli("admin", "teams", "delete", "growth")
    assert refused[0] == EXIT_REFUSED and "revoke its service accounts" in refused[2]
    revoked = json.loads(cli("admin", "service-accounts", "revoke", "growth", "ci-bot")[1])
    assert revoked["keys_disabled"] == 1
    usage = json.loads(cli("admin", "keys", "usage", "deploy", "--team", "growth", "--json")[1])
    assert usage["enabled"] is False and usage["service_account"] == "ci-bot"
    assert cli("admin", "teams", "remove-member", "growth", "ana")[0] == 0
    assert cli("admin", "teams", "delete", "growth")[0] == 0
    assert "growth" not in cli("admin", "teams", "list")[1]


def test_a_team_set_in_gateway_yaml_is_locked_on_the_cli(cli: Cli) -> None:
    cli.use_teams("search")
    code, _, err = cli("admin", "teams", "delete", "search")
    assert code == EXIT_REFUSED and "gateway.yaml" in err
    assert '"locked": true' in cli("admin", "teams", "list")[1]


def test_an_operator_issues_and_revokes_a_member_credential_from_the_cli(cli: Cli) -> None:
    cli("admin", "teams", "create", "growth")
    cli("admin", "teams", "delete", "growth")
    cli.use_teams("growth")  # deleted, but live again while gateway.yaml names it
    cli("admin", "teams", "add-member", "growth", "ana")
    terms = ("--period", "month", "--limit", "50", "--max-keys", "3", "--expires-in-days", "7")
    code, out, err = cli("admin", "teams", "issue-credential", "growth", "ana", *terms)
    assert code == 0 and out.startswith("wrm_") and out.count("\n") == 1  # the secret alone, so $(...) keeps only it
    assert out.strip() not in err and err.endswith(f"{SHOWN_ONCE}\n")
    shown = json.loads(err.removesuffix(f"{SHOWN_ONCE}\n"))
    assert (shown["max_keys"], shown["budget"]["period"], shown["budget"]["limit_usd"]) == (3, "month", "$50.00")
    lifetime = datetime.fromisoformat(shown["expires_at"]) - datetime.now(UTC)
    assert timedelta(days=6) < lifetime <= timedelta(days=7)
    assert _authenticate(cli, Plane.MEMBER, out.strip()) is None
    assert cli("admin", "teams", "revoke-credential", "growth", "ana")[0] == 0
    assert _authenticate(cli, Plane.MEMBER, out.strip()) is AuthCode.KEY_DISABLED
    assert '"ana"' in cli("admin", "teams", "show", "growth")[1]  # still a member
    code, out, err = cli("admin", "teams", "issue-credential", "growth", "bob", *terms)
    assert code == EXIT_REFUSED and not out and "wrm_" not in err
    with cli.store() as store:
        changes = [
            (row["actor_kind"], row["action"], row["target"], row["outcome"]) for row in audit_rows(store.engine)
        ]
    issue, revoke = "member_credential.issue", "member_credential.revoke"
    assert changes[-3:-1] == [("cli", issue, "ana", "done"), ("cli", revoke, "ana", "done")]
    assert changes[-1][:2] == ("cli", issue) and changes[-1][3] == "invalid_request"
