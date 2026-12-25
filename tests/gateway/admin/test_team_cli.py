"""``admin teams`` on the host: the same answers as the REST routes."""

from __future__ import annotations

import json

from tests.gateway.admin.conftest import Cli

from web_router_gateway.admin.command import EXIT_REFUSED


def test_an_operator_runs_a_team_from_the_cli(cli: Cli) -> None:
    assert cli("admin", "teams", "create", "growth")[0] == 0
    assert cli("admin", "teams", "add-member", "growth", "ana")[0] == 0
    code, out, _ = cli("admin", "keys", "create", "deploy", "--team", "growth")
    assert code == 0 and out.strip().startswith("wrk_")
    assert json.loads(cli("admin", "teams", "show", "growth")[1])["members"] == ["ana"]
    refused = cli("admin", "teams", "delete", "growth")
    assert refused[0] == EXIT_REFUSED and "disable the team's keys" in refused[2]
    assert cli("admin", "keys", "disable", "deploy", "--team", "growth")[0] == 0
    usage = json.loads(cli("admin", "keys", "usage", "deploy", "--team", "growth", "--json")[1])
    assert usage["team"] == "growth" and usage["enabled"] is False
    assert cli("admin", "teams", "remove-member", "growth", "ana")[0] == 0
    assert cli("admin", "teams", "delete", "growth")[0] == 0
    assert "growth" not in cli("admin", "teams", "list")[1]


def test_a_team_set_in_gateway_yaml_is_locked_on_the_cli(cli: Cli) -> None:
    cli.use_teams("search")
    code, _, err = cli("admin", "teams", "delete", "search")
    assert code == EXIT_REFUSED and "gateway.yaml" in err
    assert '"locked": true' in cli("admin", "teams", "list")[1]
