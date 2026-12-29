"""``webrouter-gateway team-usage`` counts what is new, then prints one team's days and what has no team."""

from __future__ import annotations

import csv
import io
from dataclasses import replace

import pytest
from sqlalchemy import Connection

from tests.gateway.accounting.db import Store
from tests.gateway.usage.helpers import CALL, DAY, NEXT_DAY, charge, on, recover
from web_router_gateway import budgets
from web_router_gateway.admin.keys import DEFAULT_TEAM, create_key
from web_router_gateway.cli import main
from web_router_gateway.storage.command import EXIT_STORE
from web_router_gateway.usage import command, roll_up, rollup

HEADER = "day,owner,service_account,vendor,method,outcome,charges,spent_usd,assumed_charges,assumed_usd\n"
RED = ("team-usage", "red", "--from", str(DAY), "--to", str(DAY))


@pytest.fixture(autouse=True)
def configured(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEB_ROUTER_GATEWAY_DATABASE_URL", store.engine.url.render_as_string(hide_password=False))


def test_it_counts_new_events_then_prints_one_team_and_what_has_none(
    store: Store, capsys: pytest.CaptureFixture[str]
) -> None:
    charge(store, "red", 15_000, on(DAY))
    charge(store, "blue", 999, on(DAY, replace(CALL, team_id="blue")))
    charge(store, "red, a day later", 999, on(NEXT_DAY))
    recover(store, "orphan", on(DAY, None))
    recover(store, "verified orphan", on(DAY, None))
    assert budgets.post_verified(store.db.connection, "verified orphan", 2_500, sink=on(NEXT_DAY, None))

    for _ in range(2):  # a second run finds nothing new and prints the same
        assert main(RED) == 0
        out, err = capsys.readouterr()
        assert out == HEADER + f"{DAY},,,exa,search,answered,1,0.015000,0,0.000000\n"
        amounts = "0.002500 USD settled and 0.010000 USD unconfirmed"
        assert err == f"webrouter-gateway: not in any team's usage: 2 charge(s), {amounts}\n"


def test_it_counts_every_batch_and_prints_each_day_of_the_range(
    store: Store, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(command, "DEFAULT_BATCH", 1)
    charge(store, "first day", 100, on(DAY))
    charge(store, "last day", 200, on(NEXT_DAY))

    assert main(("team-usage", "red", "--from", str(DAY), "--to", str(NEXT_DAY))) == 0

    first, last = (
        f"{day},,,exa,search,answered,1,{usd},0,0.000000\n" for day, usd in ((DAY, "0.000100"), (NEXT_DAY, "0.000200"))
    )
    assert capsys.readouterr().out == HEADER + first + last


def test_events_that_keep_arriving_cannot_keep_the_report_from_printing(
    store: Store, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    batches = 0

    def busy(connection: Connection, limit: int) -> int:
        nonlocal batches
        batches += 1
        assert batches <= 2, "the roll-up follows events recorded after it started"
        charge(store, f"during batch {batches}", 999, on(DAY))
        return roll_up(connection, limit)

    monkeypatch.setattr(command, "DEFAULT_BATCH", 1)
    monkeypatch.setattr(rollup, "roll_up", busy)
    for reservation_id in ("one", "two"):
        charge(store, reservation_id, 100, on(DAY))

    assert main(RED) == 0
    assert capsys.readouterr().out == HEADER + f"{DAY},,,exa,search,answered,2,0.000200,0,0.000000\n"


@pytest.mark.parametrize("lead", ["", "=", "+", "-", "@", "\t", "\r", "\n"])
def test_an_owner_that_a_spreadsheet_would_run_as_a_formula_is_printed_as_text(
    store: Store, capsys: pytest.CaptureFixture[str], lead: str
) -> None:
    owner = f"{lead}1+1"
    key = create_key(store.engine, "key", owner=owner)
    charge(store, "r", 100, on(DAY, replace(CALL, key_id=key.kid, team_id=DEFAULT_TEAM)))

    assert main(("team-usage", DEFAULT_TEAM, *RED[2:])) == 0

    (row,) = csv.DictReader(io.StringIO(capsys.readouterr().out, newline=""))
    assert row["owner"] == (f"'{owner}" if lead else owner)


def test_each_service_account_has_its_own_row_beside_an_owned_key(
    store: Store, capsys: pytest.CaptureFixture[str]
) -> None:
    holders = (("a", 15_000, None, "bot-a"), ("b", 40_000, None, "bot-b"), ("c", 100, "ada", None))
    for name, micros, owner, account in holders:
        key = create_key(store.engine, name, owner=owner, service_account=account)
        charge(store, name, micros, on(DAY, replace(CALL, key_id=key.kid, team_id=DEFAULT_TEAM)))

    assert main(("team-usage", DEFAULT_TEAM, *RED[2:])) == 0

    rows = csv.DictReader(io.StringIO(capsys.readouterr().out, newline=""))
    assert {(row["owner"], row["service_account"], row["spent_usd"]) for row in rows} == {
        ("", "bot-a", "0.015000"),
        ("", "bot-b", "0.040000"),
        ("ada", "", "0.000100"),
    }


def test_a_team_with_no_usage_is_named_instead_of_reading_as_no_spend(
    store: Store, capsys: pytest.CaptureFixture[str]
) -> None:
    charge(store, "red", 100, on(DAY))
    assert main(("team-usage", "rde", *RED[2:])) == 0
    out, err = capsys.readouterr()
    assert out == HEADER and err == f"webrouter-gateway: no usage recorded for team 'rde' from {DAY} to {DAY}\n"


def test_a_range_that_ends_before_it_starts_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(("team-usage", "red", "--from", str(NEXT_DAY), "--to", str(DAY))) == command.EXIT_USAGE
    out, err = capsys.readouterr()
    assert out == "" and err == f"webrouter-gateway: --from {NEXT_DAY} is after --to {DAY}\n"


def test_an_unreachable_database_is_reported_without_its_password(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WEB_ROUTER_GATEWAY_DATABASE_URL", "postgresql://gw:hunter2-secret@127.0.0.1:1/gw")
    assert main(RED) == EXIT_STORE
    out, err = capsys.readouterr()
    assert "cannot use the postgresql database" in err and "hunter2-secret" not in out + err


def test_a_database_that_fails_after_opening_is_reported_not_raised(
    store: Store, capsys: pytest.CaptureFixture[str]
) -> None:
    with store.db.transaction():
        store.db.execute("DROP TABLE usage_cursor")
    assert main(RED) == EXIT_STORE
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("webrouter-gateway: cannot read usage from the database: ")
    assert "usage_cursor" in err and "SELECT" not in err
