"""The gateway.yaml schema: every section is optional, and every id another section names must exist."""

from __future__ import annotations

from collections.abc import Iterable

from pydantic import model_validator

from web_router_gateway.config.base import Section
from web_router_gateway.config.schema_access import Credential, CredentialSet, Lane, Team
from web_router_gateway.config.schema_browser import Browser
from web_router_gateway.config.schema_limits import Limits
from web_router_gateway.config.schema_notifications import Notifications
from web_router_gateway.config.schema_policy import BudgetSettings, Policy, Routing, Telemetry
from web_router_gateway.config.schema_server import Database, Logging, Secrets, Server
from web_router_gateway.config.schema_timeouts import Timeouts
from web_router_gateway.constants import (
    MSG_BROWSER_DOMAINS,
    MSG_DUPLICATE_ID,
    MSG_DUPLICATE_PERIOD,
    MSG_LANE_VENDORS,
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
    browser: Browser = Browser()
    notifications: Notifications = Notifications()

    @model_validator(mode="after")
    def _ids_resolve(self) -> GatewayConfig:
        credentials = _unique("credentials", (c.id for c in self.credentials))
        sets = _unique("credential_sets", (s.id for s in self.credential_sets))
        lanes = _unique("lanes", (lane.id for lane in self.lanes))
        profiles = _unique("routing.profiles", (p.id for p in self.routing.profiles))
        _unique("teams", (team.id for team in self.teams))
        _unique("notifications.destinations", (d.id for d in self.notifications.destinations))
        for credential_set in self.credential_sets:
            _known(f"credential_sets.{credential_set.id}.members", credential_set.members, "credentials", credentials)
        vendor = {credential.id: credential.vendor for credential in self.credentials}
        vendors = {one.id: frozenset(vendor[member] for member in one.members) for one in self.credential_sets}
        for lane in self.lanes:
            field = f"lanes.{lane.id}.sets"
            _known(field, _unique(field, (entry.set for entry in lane.sets)), "credential_sets", sets)
            first = lane.sets[0].set
            if others := [entry.set for entry in lane.sets if vendors[entry.set] != vendors[first]]:
                raise ValueError(MSG_LANE_VENDORS.format(field=field, first=first, others=", ".join(others)))
        for team in self.teams:
            _known(f"teams.{team.id}.lane", [team.lane] if team.lane else [], "lanes", lanes)
            _known(f"teams.{team.id}.profile", [team.profile] if team.profile else [], "routing.profiles", profiles)
            _unique(f"teams.{team.id}.budgets", (budget.period for budget in team.budgets), MSG_DUPLICATE_PERIOD)
        return self

    @model_validator(mode="after")
    def _no_domain_rule_goes_unenforced(self) -> GatewayConfig:
        domains = self.policy.default.domains
        if self.browser.enabled and (domains.deny or domains.allow):
            raise ValueError(MSG_BROWSER_DOMAINS)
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
