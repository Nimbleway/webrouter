"""Moving a key to another team, the CLI's and the admin REST API's shared operation.

From the move on, the key's calls count against its new team's budgets and limits. Spend already
charged, and the hold of a call running during the move, stay with the team the call was made in:
a call is held, settled and recorded under the team it started with. Every process sees the new
team within a second; one that cannot read the configuration version keeps a key's old team until
its cached entry expires, after at most 30 seconds.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, Engine

from web_router_gateway.admin import keys, teams, views
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.storage.engine import transaction

MSG_SAME_TEAM = "the key is already in that team"
MSG_ACCOUNT_KEY = "a service account's key stays in its account's team: make a new key in the other team"
MSG_MEMBER_KEY = "a key a team member made stays in its team: make a new key in the other team"


def move(engine: Engine | Connection, name: str, team: str, to: str, locked: teams.Locked) -> dict[str, Any]:
    """Move the key ``name`` from ``team`` to ``to``, which must be live; returns its view there.

    Given a connection, the move runs in its transaction, which the caller commits.
    """
    teams.check_team(to)
    key = keys.find_key(engine, name, team)
    if key.service_account is not None:
        raise AdminError(AdminCode.KEY_HELD_BY_ACCOUNT, MSG_ACCOUNT_KEY)
    if key.issued_by is not None:  # the member's credential manages keys in their own team only
        raise AdminError(AdminCode.KEY_MADE_BY_MEMBER, MSG_MEMBER_KEY)
    if to == team:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_SAME_TEAM)
    with transaction(engine) as connection:
        # A deleted team's keys stay off. A plain read: locking this team too could deadlock opposite moves.
        teams.check_live(connection, team, locked)
        teams.live_team(connection, to, locked)  # locked until the move commits: a delete of it waits
        return views.key_view(keys.move_key(connection, key, to))
