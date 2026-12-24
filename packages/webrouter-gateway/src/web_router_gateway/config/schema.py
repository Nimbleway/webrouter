"""The gateway.yaml schema: every section is optional, and every id another section names must exist."""

from __future__ import annotations

from collections.abc import Iterable

from pydantic import model_validator

from web_router_gateway.config.base import Section
from web_router_gateway.config.schema_access import Credential, CredentialSet, Lane, Team
from web_router_gateway.config.schema_limits import Limits
from web_router_gateway.config.schema_policy import BudgetSettings, Policy, Routing, Telemetry
from web_router_gateway.config.schema_server import Database, Logging, Secrets, Server
from web_router_gateway.config.schema_timeouts import Timeouts
from web_router_gateway.constants import (
    DEADLINE_MARGIN_SECONDS,
    MSG_DUPLICATE_ID,
    MSG_DUPLICATE_PERIOD,
    MSG_INGRESS_TOO_SHORT,
    MSG_UNKNOWN_ID,
)


class GatewayConfig(Section):
    """The Gateway's infrastructure settings. Teams' keys, budgets and users live in its database."""

    server: Server = Server()
    data_dir: str | None = None
    database: Database = Database()
    secrets: Secrets = Secrets()
    logging: Logging = Logging()
    # Keyless backends reach remote services, so the Gateway enables them only when the operator does.
    keyless: bool = False
    credentials: tuple[Credential, ...] = ()
    credential_sets: tuple[CredentialSet, ...] = ()
    lanes: tuple[Lane, ...] = ()
    routing: Routing = Routing()
    policy: Policy = Policy()
    budgets: BudgetSettings = BudgetSettings()
    teams: tuple[Team, ...] = ()
    limits: Limits = Limits()
    timeouts: Timeouts = Timeouts()
    telemetry: Telemetry = Telemetry()

    @model_validator(mode="after")
    def _ids_resolve(self) -> GatewayConfig:
        credentials = _unique("credentials", (c.id for c in self.credentials))
        sets = _unique("credential_sets", (s.id for s in self.credential_sets))
        lanes = _unique("lanes", (lane.id for lane in self.lanes))
        _unique("routing.profiles", (p.id for p in self.routing.profiles))
        _unique("teams", (team.id for team in self.teams))
        for credential_set in self.credential_sets:
            _known(f"credential_sets.{credential_set.id}.members", credential_set.members, "credentials", credentials)
        for lane in self.lanes:
            _known(f"lanes.{lane.id}.sets", (entry.set for entry in lane.sets), "credential_sets", sets)
        for team in self.teams:
            _known(f"teams.{team.id}.lane", [team.lane] if team.lane else [], "lanes", lanes)
            _unique(f"teams.{team.id}.budgets", (budget.period for budget in team.budgets), MSG_DUPLICATE_PERIOD)
        return self

    @model_validator(mode="after")
    def _ingress_outlasts_a_call(self) -> GatewayConfig:
        ingress = self.timeouts.ingress_seconds
        needed = self.timeouts.call_seconds + self.limits.wait_seconds + DEADLINE_MARGIN_SECONDS
        if ingress is not None and ingress < needed:
            message = MSG_INGRESS_TOO_SHORT.format(ingress=ingress, margin=DEADLINE_MARGIN_SECONDS, needed=needed)
            raise ValueError(message)
        return self


def _unique(section: str, ids: Iterable[str], message: str = MSG_DUPLICATE_ID) -> set[str]:
    seen: set[str] = set()
    for item in ids:
        if item in seen:
            raise ValueError(f"{section}: " + message.format(id=item))
        seen.add(item)
    return seen


def _known(field: str, names: Iterable[str], section: str, defined: set[str]) -> None:
    for name in names:
        if name not in defined:
            raise ValueError(MSG_UNKNOWN_ID.format(field=field, id=name, section=section))
