"""``admin teams`` and ``admin service-accounts`` on the host: the same answers as the REST routes."""

from __future__ import annotations

import json

from tests.gateway.admin.conftest import Cli

from web_router_gateway.admin.command import EXIT_REFUSED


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
    enable = cli("admin", "keys", "enable", "deploy", "--team", "growth")
    assert enable[0] == EXIT_REFUSED and "service account is revoked" in enable[2]
    assert cli("admin", "teams", "remove-member", "growth", "ana")[0] == 0
    assert cli("admin", "teams", "delete", "growth")[0] == 0
    assert "growth" not in cli("admin", "teams", "list")[1]


def test_a_team_set_in_gateway_yaml_is_locked_on_the_cli(cli: Cli) -> None:
    cli.use_teams("search")
    code, _, err = cli("admin", "teams", "delete", "search")
    assert code == EXIT_REFUSED and "gateway.yaml" in err
    assert '"locked": true' in cli("admin", "teams", "list")[1]


def test_text_the_database_cannot_store_is_refused_on_the_cli(cli: Cli) -> None:
    bad = "ci\udcffbot"  # what Python makes of an argument the shell passed undecoded
    for argv in (
        ("admin", "keys", "create", "deploy", "--service-account", bad),
        ("admin", "teams", "show", bad),
    ):
        code, _, err = cli(*argv)
        assert code == EXIT_REFUSED and err.startswith("webrouter-gateway:")
