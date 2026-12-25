"""The operator's first run on the CLI: bootstrap, a limited key shown once, its spend, then disable it."""

from __future__ import annotations

import json

import pytest
from tests.gateway.admin.conftest import Cli

from web_router_gateway.admin.command import EXIT_REFUSED
from web_router_gateway.admin.views import SHOWN_ONCE
from web_router_gateway.auth import AuthCode, Authenticator, AuthError, KeyCache, ParsedKey, Plane, parse
from web_router_gateway.budgets import Outcome, reserve, settle
from web_router_gateway.budgets.key_windows import open_windows
from web_router_gateway.storage import GatewayStoreError
from web_router_gateway.storage.compat import MSG_EMPTY


def _key(token: str) -> ParsedKey:
    parsed = parse(token)
    assert parsed is not None, "not a well-formed key"
    return parsed


def _authenticate(cli: Cli, plane: Plane, token: str) -> AuthCode | None:
    with cli.store() as store:
        try:
            Authenticator(plane, KeyCache(store.engine)).authenticate(f"Bearer {token}")
        except AuthError as refusal:
            return refusal.code
    return None


def test_a_new_operator_creates_a_limited_key_reads_its_spend_and_disables_it(cli: Cli) -> None:
    code, admin_token, err = cli("admin", "bootstrap")
    assert code == 0 and SHOWN_ONCE in err
    assert _authenticate(cli, Plane.ADMIN, admin_token.strip()) is None

    code, out, err = cli("admin", "keys", "create", "ci-bot", "--limit", "5", "--period", "day")
    token = out.strip()
    assert code == 0 and _key(token).plane is Plane.DATA
    assert out == token + "\n", "stdout carries the key alone"
    assert "day budget $5.00 (hard)" in err and SHOWN_ONCE in err
    assert _authenticate(cli, Plane.DATA, token) is None

    with cli.store() as store, store.engine.connect() as connection:
        windows = open_windows(connection, _key(token).kid)
        assert reserve(connection, "call-1", windows, 1_000_000, expires_at=2**40).outcome is Outcome.ADMITTED
        assert settle(connection, "call-1", 250_000)

    code, out, _ = cli("admin", "keys", "usage", "ci-bot", "--json")
    view = json.loads(out)
    assert code == 0 and view["enabled"] is True and token not in out
    assert view["budgets"][0]["spent_usd"] == "$0.25" and view["budgets"][0]["remaining_usd"] == "$4.75"

    code, out, _ = cli("admin", "keys", "disable", "ci-bot")
    assert code == 0 and "is disabled" in out
    assert _authenticate(cli, Plane.DATA, token) is AuthCode.KEY_DISABLED

    assert cli("admin", "keys", "enable", "ci-bot")[0] == 0
    assert _authenticate(cli, Plane.DATA, token) is None


def test_usage_reads_the_window_opened_in_the_configured_time_zone(cli: Cli) -> None:
    cli.use_timezone("Asia/Tokyo")  # its midnight is never UTC's, so a UTC lookup would find no window
    _, token, _ = cli("admin", "keys", "create", "ci-bot", "--limit", "5", "--period", "day")
    with cli.store() as store, store.engine.connect() as connection:
        windows = open_windows(connection, _key(token.strip()).kid, timezone="Asia/Tokyo")
        assert reserve(connection, "call-1", windows, 1_000_000, expires_at=2**40).outcome is Outcome.ADMITTED
        assert settle(connection, "call-1", 250_000)
    view = json.loads(cli("admin", "keys", "usage", "ci-bot", "--json")[1])
    assert view["budgets"][0]["window_open"] is True and view["budgets"][0]["spent_usd"] == "$0.25"


def test_a_hard_soft_switch_reaches_the_window_in_the_configured_time_zone(cli: Cli) -> None:
    cli.use_timezone("Asia/Tokyo")  # its day never starts at UTC midnight, so a UTC lookup would miss the window
    _, token, _ = cli("admin", "keys", "create", "ci-bot", "--limit", "5", "--period", "day")
    with cli.store() as store, store.engine.connect() as connection:
        open_windows(connection, _key(token.strip()).kid, timezone="Asia/Tokyo")
    out = cli("admin", "keys", "budget", "ci-bot", "--period", "day", "--limit", "5", "--soft", "--json")[1]
    assert json.loads(out)["budgets"][0]["window_hard"] is False


def test_bootstrap_is_refused_once_an_admin_key_exists_unless_recovering(cli: Cli) -> None:
    first = cli("admin", "bootstrap")[1].strip()
    code, out, err = cli("admin", "bootstrap")
    assert (code, out) == (EXIT_REFUSED, "") and "already exists" in err and _key(first).kid in err
    code, second, _ = cli("admin", "bootstrap", "--recover", "--actor", "recovery")
    assert code == 0 and second.strip() != first


def test_a_recovered_operator_revokes_the_lost_admin_key_for_good(cli: Cli) -> None:
    _, lost, _ = cli("admin", "bootstrap")
    code, kept, err = cli("admin", "bootstrap", "--recover")
    lost_kid = _key(lost.strip()).kid
    assert code == 0 and f"these admin keys still work: {lost_kid};" in err
    assert cli("admin", "revoke", lost_kid)[0] == 0
    assert _authenticate(cli, Plane.ADMIN, lost.strip()) is AuthCode.KEY_DISABLED
    assert _authenticate(cli, Plane.ADMIN, kept.strip()) is None
    code, out, err = cli("admin", "revoke", "wra_nope")
    assert (code, out) == (EXIT_REFUSED, "") and "no admin key has that key id" in err and "wra_nope" not in err


def test_the_secret_is_never_shown_again(cli: Cli) -> None:
    token = cli("admin", "keys", "create", "ci-bot")[1].strip()
    secret = _key(token).secret
    for argv in (("usage", "ci-bot"), ("usage", "ci-bot", "--json"), ("disable", "ci-bot", "--json")):
        _, out, err = cli("admin", "keys", *argv)
        assert secret not in out + err


def test_json_create_carries_the_key_and_the_usage_view(cli: Cli) -> None:
    code, out, _ = cli("admin", "keys", "create", "ci-bot", "--owner", "ops", "--json")
    view = json.loads(out)
    assert code == 0 and _key(view["key"]).plane is Plane.DATA
    assert (view["name"], view["team"], view["owner"], view["budgets"]) == ("ci-bot", "default", "ops", [])


def test_create_takes_allowed_ranges_and_usage_shows_them(cli: Cli) -> None:
    ranges = ("--allow-cidr", "10.0.0.0/8", "--allow-cidr", "2001:db8::/32")
    code, _, err = cli("admin", "keys", "create", "ci-bot", *ranges)
    assert code == 0 and "allowed from: 10.0.0.0/8, 2001:db8::/32" in err
    code, out, _ = cli("admin", "keys", "usage", "ci-bot", "--json")
    assert code == 0 and json.loads(out)["allowed_cidrs"] == ["10.0.0.0/8", "2001:db8::/32"]


def test_budget_set_soft_then_clear(cli: Cli) -> None:
    cli("admin", "keys", "create", "ci-bot")
    code, out, _ = cli("admin", "keys", "budget", "ci-bot", "--period", "month", "--limit", "50", "--soft", "--json")
    budget = json.loads(out)["budgets"][0]
    assert code == 0 and (budget["period"], budget["hard"], budget["limit_usd"]) == ("month", False, "$50.00")
    assert (budget["window_open"], budget["window_hard"]) == (False, False)
    code, out, _ = cli("admin", "keys", "budget", "ci-bot", "--period", "month", "--clear", "--json")
    assert code == 0 and json.loads(out)["budgets"] == []


def test_a_new_limit_keeps_a_soft_budget_soft_until_told_hard(cli: Cli) -> None:
    _, out, _ = cli("admin", "keys", "create", "ci", "--period", "month", "--limit", "50", "--soft", "--json")
    with cli.store() as store, store.engine.connect() as connection:
        open_windows(connection, _key(json.loads(out)["key"]).kid)

    def month(*flags: str) -> dict[str, object]:
        code, out, _ = cli("admin", "keys", "budget", "ci", "--period", "month", "--limit", "100", *flags, "--json")
        assert code == 0
        return dict(json.loads(out)["budgets"][0])

    assert (month()["hard"], month()["window_hard"]) == (False, False)
    assert (month("--hard")["hard"], month()["window_hard"]) == (True, True)


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (("create", "ci-bot"), "already exists"),
        (("create", "Bad Name"), "a key name is"),
        (("create", "x", "--limit", "5"), "--limit and --period together"),
        (("create", "x", "--soft"), "--soft and --hard apply to a budget limit"),
        (("budget", "ci-bot", "--period", "day", "--clear", "--hard"), "--soft and --hard apply to a budget limit"),
        (("create", "x", "--allow-cidr", "10.0.0.300"), "each allowed client range is an IP address or CIDR range"),
        (("create", "x", "--allow-cidr", "0.0.0.0/0"), "may not cover every address"),
        (("create", "x", "--limit", "0", "--period", "day"), "positive amount"),
        (("create", "x", "--limit", "nan", "--period", "day"), "positive amount"),
        (("budget", "ci-bot", "--period", "day"), "either --limit or --clear"),
        (("budget", "ci-bot", "--period", "day", "--limit", "1", "--clear"), "either --limit or --clear"),
        (("usage", "nope"), "no key has that name"),
        (("disable", "nope"), "no key has that name"),
    ],
)
def test_refusals_exit_one_with_the_reason(cli: Cli, argv: tuple[str, ...], message: str) -> None:
    cli("admin", "keys", "create", "ci-bot")
    code, out, err = cli("admin", "keys", *argv)
    assert (code, out) == (EXIT_REFUSED, "") and message in err


@pytest.mark.parametrize("argv", [("keys", "create", "x", "--lim", "5", "--period", "day"), ("bootstrap", "--rec")])
def test_a_shortened_option_is_not_guessed(cli: Cli, argv: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit) as refused:
        cli("admin", *argv)
    assert refused.value.code == 2


def test_a_store_without_the_schema_is_refused_with_the_fix(cli: Cli, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_schema(*_args: object, **_kwargs: object) -> None:
        raise GatewayStoreError(MSG_EMPTY)

    monkeypatch.setattr("web_router_gateway.admin.command.open_store", no_schema)
    code, _, err = cli("admin", "keys", "usage", "ci-bot")
    assert code == EXIT_REFUSED and "migrate" in err
