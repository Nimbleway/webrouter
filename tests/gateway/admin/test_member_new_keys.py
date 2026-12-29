"""How many keys a member can make in a day, whatever became of them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, update

from web_router_gateway.admin import members, teams
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.storage.models import virtual_key


def test_a_days_new_keys_are_limited_and_disabled_ones_count(
    engine: Engine, kid: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(members, "MAX_NEW_KEYS", 2)

    def make(name: str, holder: str = kid, team: str = "growth") -> None:
        members.create_own(engine, team, holder, name)
        members.disable_own(engine, team, holder, name)

    make("first")
    make("second")
    with pytest.raises(AdminError) as refusal:
        make("third")
    assert (refusal.value.code, refusal.value.message) == (AdminCode.KEY_LIMIT_REACHED, members.MSG_DAY_LIMIT)
    teams.create_team(engine, "sales", ())
    for team, member in (("growth", "bob"), ("sales", "ana")):  # a teammate, and a namesake in another team
        teams.add_member(engine, team, member, ())
        _, shown = members.issue(engine, team, member, period="day", limit_usd="1")
        make("third-by-" + member, str(shown["kid"]), team)
    with engine.begin() as connection:
        a_day_ago = datetime.now(UTC) - timedelta(days=1)
        connection.execute(update(virtual_key).where(virtual_key.c.alias == "first").values(created_at=a_day_ago))
    make("third")
