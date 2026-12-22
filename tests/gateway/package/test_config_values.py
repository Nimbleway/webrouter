"""Single values in gateway.yaml: addresses, ports, prices, budgets and time zones."""

from __future__ import annotations

import pytest

from tests.gateway.package.conftest import WriteConfig, config_error
from web_router_gateway.config import load_config, schema_policy


@pytest.mark.parametrize(
    ("client_ip", "expected"),
    [
        ("{mode: forwarded}", "forwarded mode needs at least one trusted proxy"),
        ("{mode: forwarded, trusted_proxies: [0.0.0.0/0]}", "0.0.0.0/0 trusts every address"),
        ("{mode: forwarded, trusted_proxies: ['::/0']}", "::/0 trusts every address"),
        ("{mode: forwarded, trusted_proxies: [caddy]}", "caddy is not an IP address"),
    ],
)
def test_client_ip_refuses_unsafe_forwarding(write_config: WriteConfig, client_ip: str, expected: str) -> None:
    assert expected in config_error(write_config, f"server: {{client_ip: {client_ip}}}\n")


def test_forwarded_mode_accepts_named_proxies(write_config: WriteConfig) -> None:
    text = "server: {client_ip: {mode: forwarded, trusted_proxies: [172.18.0.2, 10.0.0.0/8, 'fd00::/8']}}\n"
    assert load_config(write_config(text), environ={}).config.server.client_ip.mode == "forwarded"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("server: {data: {port: true}}\n", "server.data.port: must be a number, not true or false"),
        (
            "policy: {default: {max_cost_per_call_usd: true}}\n",
            "policy.default.max_cost_per_call_usd: must be a number",
        ),
        (
            "teams: [{id: t, budgets: [{limit_usd: true, period: day}]}]\n",
            "teams.0.budgets.0.limit_usd: must be a number",
        ),
        (
            "credentials: [{id: a, vendor: exa, stored: true, values: {api_key: env:A}}]\n",
            "credentials.0: give a credential either values",
        ),
        ("budgets: {timezone: Europe}\n", "Europe is not a known time zone"),
        ("server: {admin: {port: 0}}\n", "server.admin.port"),
        ("policy: {default: {unpriced: maybe}}\n", "must be deny, unmetered or flat:"),
        ("policy: {default: {unpriced: '5'}}\n", "must be deny, unmetered or flat:"),
        ("policy: {default: {unpriced: 'flat:-1'}}\n", "must be deny, unmetered or flat:"),
        ("policy: {default: {unpriced: 'flat:inf'}}\n", "must be deny, unmetered or flat:"),
        ("policy: {default: {max_cost_per_call_usd: .inf}}\n", "policy.default.max_cost_per_call_usd"),
        ("budgets: {timezone: Mars/Olympus}\n", "Mars/Olympus is not a known time zone"),
        ("budgets: {timezone: '/etc/localtime'}\n", "is not a known time zone"),
        ("teams: [{id: t, budgets: [{limit_usd: 0, period: month}]}]\n", "teams.0.budgets.0.limit_usd"),
        ("teams: [{id: t, budgets: [{limit_usd: .inf, period: month}]}]\n", "teams.0.budgets.0.limit_usd"),
    ],
)
def test_values_are_checked(write_config: WriteConfig, text: str, expected: str) -> None:
    assert expected in config_error(write_config, text)


def test_ports_operators_write_are_accepted(write_config: WriteConfig) -> None:
    assert load_config(write_config("server: {data: {port: '8080'}}\n"), environ={}).config.server.data.port == 8080


@pytest.mark.parametrize("unpriced", ["deny", "unmetered", "flat:0.01", "flat:0"])
def test_unpriced_accepts_its_three_forms(write_config: WriteConfig, unpriced: str) -> None:
    loaded = load_config(write_config(f"policy: {{default: {{unpriced: '{unpriced}'}}}}\n"), environ={})
    assert loaded.config.policy.default.unpriced == unpriced


@pytest.mark.parametrize("error", [IsADirectoryError, PermissionError])
def test_a_time_zone_the_os_cannot_open_is_a_config_error(
    write_config: WriteConfig, monkeypatch: pytest.MonkeyPatch, error: type[OSError]
) -> None:
    # With the tzdata package, a tz directory such as `Europe` raises an OSError instead of "not found".
    def refuse(zone: str) -> None:
        raise error(zone)

    monkeypatch.setattr(schema_policy, "ZoneInfo", refuse)
    assert "Europe is not a known time zone" in config_error(write_config, "budgets: {timezone: Europe}\n")


def test_a_team_has_one_budget_per_period(write_config: WriteConfig) -> None:
    budgets = "teams: [{{id: t, budgets: [{{limit_usd: 5, period: day}}, {{limit_usd: 1, period: {0}}}]}}]\n"
    assert "teams.t.budgets: two budgets for one period 'day'" in config_error(write_config, budgets.format("day"))
    loaded = load_config(write_config(budgets.format("month")), environ={}).config
    assert [budget.period for budget in loaded.teams[0].budgets] == ["day", "month"]
