"""A usage read shows the caller's own team, grouped, and nothing of any other."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from sqlalchemy import insert

from tests.gateway.accounting.db import Store
from tests.gateway.usage.helpers import CALL, DAY, HOLD, NEXT_DAY, catch_up, charge, on, recover
from web_router_gateway import budgets
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.storage.events import AttemptRecord
from web_router_gateway.storage.models import virtual_key
from web_router_gateway.usage import DailyUsage, team_usage

ANSWERED = DailyUsage(DAY, "ada", "exa", "search", "answered", 2, 300, 0, 0)


def _caller(team: str | None, plane: Plane = Plane.DATA) -> Principal:
    return Principal(plane, "kid", team, None, None, frozenset())


def _key(store: Store, kid: str, team: str, owner: str) -> None:
    row = {"kid": kid, "secret_hash": kid, "team": team, "owner": owner, "created_at": datetime.now(UTC)}
    with store.db.transaction():
        store.db.connection.execute(insert(virtual_key).values(row))


def _two_teams(store: Store) -> None:
    for kid, team, owner in (("key_a", "red", "ada"), ("key_b", "red", "ada"), ("key_c", "blue", "bo")):
        _key(store, kid, team, owner)
    charge(store, "a", 100, on(DAY))
    charge(store, "b", 200, on(DAY, replace(CALL, key_id="key_b")))
    charge(store, "c", 999, on(DAY, replace(CALL, key_id="key_c", team_id="blue")))
    recover(store, "nobody's", on(DAY, None))
    catch_up(store)


def test_a_team_reads_its_own_usage_by_owner_and_no_other(store: Store) -> None:
    _two_teams(store)
    read = {team: team_usage(store.db.connection, _caller(team), DAY, DAY) for team in ("red", "blue", "green")}
    assert read == {
        "red": [ANSWERED],
        "blue": [replace(ANSWERED, owner="bo", charges=1, spent_micros=999)],
        "green": [],
    }


@pytest.mark.parametrize("caller", [_caller(None, Plane.ADMIN), _caller("")], ids=["admin key", "empty team"])
def test_a_caller_without_a_team_is_refused_not_shown_unattributed_usage(store: Store, caller: Principal) -> None:
    _two_teams(store)
    with pytest.raises(ValueError, match="belongs to a team"):
        team_usage(store.db.connection, caller, DAY, DAY)


def test_each_provider_method_outcome_and_day_is_its_own_row(store: Store) -> None:
    failed = replace(CALL, selected_backend=None, outcome="failed")
    calls = [CALL, failed, replace(CALL, method="extract"), replace(CALL, selected_backend="tavily")]
    for n, call in enumerate(calls):
        charge(store, f"r{n}", 100, on(DAY, call))
    charge(store, "tomorrow", 100, on(NEXT_DAY))
    recover(store, "unknown", on(NEXT_DAY, replace(CALL, method="answer")))
    catch_up(store)

    one = replace(ANSWERED, owner=None, charges=1, spent_micros=100)
    today = {
        one,
        replace(one, provider=None, outcome="failed"),
        replace(one, method="extract"),
        replace(one, provider="tavily"),
    }
    tomorrow = {
        replace(one, day=NEXT_DAY),
        DailyUsage(NEXT_DAY, None, "exa", "answer", "answered", 1, 0, 1, HOLD),
    }
    caller = _caller("red")
    assert set(team_usage(store.db.connection, caller, DAY, DAY)) == today
    assert set(team_usage(store.db.connection, caller, NEXT_DAY, NEXT_DAY)) == tomorrow
    both = team_usage(store.db.connection, caller, DAY, NEXT_DAY)
    assert [row.day for row in both] == [DAY] * len(today) + [NEXT_DAY] * len(tomorrow)


@pytest.mark.parametrize(
    ("tried", "named"),
    [(["exa"], "exa"), (["exa", "exa"], "exa"), (["exa", "tavily"], None), ([], None)],
    ids=["one", "one twice", "several", "none recorded"],
)
def test_a_failed_charge_names_the_provider_it_tried_unless_there_were_several(
    store: Store, tried: list[str], named: str | None
) -> None:
    attempts = tuple(AttemptRecord(provider=provider, outcome="failed") for provider in tried)
    charge(store, "r", 100, on(DAY, replace(CALL, selected_backend=None, outcome="failed", attempts=attempts)))
    catch_up(store)
    row = DailyUsage(DAY, None, named, "search", "failed", 1, 100, 0, 0)
    assert team_usage(store.db.connection, _caller("red"), DAY, DAY) == [row]


def test_a_correction_that_names_the_provider_leaves_no_empty_row(store: Store) -> None:
    recover(store, "r", on(DAY, replace(CALL, selected_backend=None, outcome=None)))
    catch_up(store)
    assert budgets.settle(store.db.connection, "r", 100, sink=on(NEXT_DAY))
    catch_up(store)
    corrected = replace(ANSWERED, owner=None, charges=1, spent_micros=100)
    assert team_usage(store.db.connection, _caller("red"), DAY, NEXT_DAY) == [corrected]


def test_a_key_of_another_team_does_not_lend_its_owner(store: Store) -> None:
    _key(store, "key_a", "blue", "bo")
    charge(store, "a", 100, on(DAY))
    catch_up(store)
    unnamed = replace(ANSWERED, owner=None, charges=1, spent_micros=100)
    assert team_usage(store.db.connection, _caller("red"), DAY, DAY) == [unnamed]
