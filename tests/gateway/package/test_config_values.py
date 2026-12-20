"""Single values in gateway.yaml: addresses, URLs, ports, prices, budgets and time zones."""

from __future__ import annotations

import pytest

from tests.gateway.package.conftest import WriteConfig, config_error
from web_router_gateway.config import load_config, schema_policy
from web_router_gateway.errors import GatewayConfigError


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


_URL_ERROR = "must be an http or https URL"
# The fullwidth number sign normalizes to "#", and urlsplit's own error would quote the password.
_BAD_HOST_URL = "https://admin:hunter2@host\uff03.example.com/"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("server: {public_url: webrouter.example.com}\n", f"server.public_url: {_URL_ERROR}"),
        ("server: {public_url: 'ftp://webrouter.example.com'}\n", _URL_ERROR),
        ("server: {public_url: 'https://'}\n", _URL_ERROR),
        ("server: {public_url: 'https://ops:hunter2@webrouter.example.com'}\n", _URL_ERROR),
        ("server: {public_url: 'https://webrouter.example.com:99999'}\n", _URL_ERROR),
        (f"server: {{public_url: '{_BAD_HOST_URL}'}}\n", f"server.public_url: {_URL_ERROR}"),
        (f"telemetry: {{otlp_endpoint: '{_BAD_HOST_URL}'}}\n", f"telemetry.otlp_endpoint: {_URL_ERROR}"),
        ("telemetry: {otlp_endpoint: 'http://user:token@collector:4318'}\n", f"telemetry.otlp_endpoint: {_URL_ERROR}"),
        ("server: {data: {port: true}}\n", "server.data.port: must be a number, not true or false"),
        ("lanes: [{id: l, sets: [{set: s, weight: true}]}]\n", "lanes.0.sets.0.weight: must be a number"),
        ("lanes: [{id: l, sets: [{set: s}], rpm: true}]\n", "lanes.0.rpm: must be a number"),
        ("privacy: {event_retention_days: true}\n", "privacy.event_retention_days: must be a number"),
        (
            "policy: {default: {max_cost_per_call_usd: true}}\n",
            "policy.default.max_cost_per_call_usd: must be a number",
        ),
        (
            "teams: [{id: t, budgets: [{limit_usd: true, period: day}]}]\n",
            "teams.0.budgets.0.limit_usd: must be a number",
        ),
        ("teams: [{id: t, budgets: [{limit_usd: 5, period: day, alerts: [true]}]}]\n", "alerts.0: must be a number"),
        ("budgets: {timezone: Europe}\n", "Europe is not a known time zone"),
        ("server: {admin: {port: 0}}\n", "server.admin.port"),
        ("policy: {default: {unpriced: maybe}}\n", "must be deny, unmetered or flat:"),
        ("policy: {default: {unpriced: '5'}}\n", "must be deny, unmetered or flat:"),
        ("policy: {default: {unpriced: 'flat:-1'}}\n", "must be deny, unmetered or flat:"),
        ("policy: {default: {unpriced: 'flat:inf'}}\n", "must be deny, unmetered or flat:"),
        ("policy: {default: {max_cost_per_call_usd: .inf}}\n", "policy.default.max_cost_per_call_usd"),
        ("budgets: {timezone: Mars/Olympus}\n", "Mars/Olympus is not a known time zone"),
        ("budgets: {timezone: '/etc/localtime'}\n", "is not a known time zone"),
        ("teams: [{id: t, budgets: [{limit_usd: 5, period: month, alerts: [1.5]}]}]\n", "fraction of the limit"),
        ("teams: [{id: t, budgets: [{limit_usd: 5, period: month, alerts: [0]}]}]\n", "fraction of the limit"),
        ("teams: [{id: t, budgets: [{limit_usd: 0, period: month}]}]\n", "teams.0.budgets.0.limit_usd"),
        ("teams: [{id: t, budgets: [{limit_usd: .inf, period: month}]}]\n", "teams.0.budgets.0.limit_usd"),
    ],
)
def test_values_are_checked(write_config: WriteConfig, text: str, expected: str) -> None:
    message = config_error(write_config, text)
    assert expected in message
    assert "hunter2" not in message


def test_a_url_variable_with_a_bad_host_hides_its_password() -> None:
    with pytest.raises(GatewayConfigError) as caught:
        load_config(environ={"WEB_ROUTER_GATEWAY_PUBLIC_URL": _BAD_HOST_URL})
    assert _URL_ERROR in str(caught.value)
    assert "hunter2" not in str(caught.value)


def test_ports_and_urls_operators_write_are_accepted(write_config: WriteConfig) -> None:
    text = "server: {data: {port: '8080'}, public_url: 'https://gw.example.com:8443/webrouter'}\n"
    server = load_config(write_config(text), environ={}).config.server
    assert (server.data.port, server.public_url) == (8080, "https://gw.example.com:8443/webrouter")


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
