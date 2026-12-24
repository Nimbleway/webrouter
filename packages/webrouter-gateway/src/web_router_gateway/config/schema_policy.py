"""How calls are routed and governed: routing profiles, policy, budget behaviour and telemetry."""

from __future__ import annotations

import math
from zoneinfo import available_timezones

from pydantic import Field, field_validator

from web_router_gateway.config.base import Id, Section, Usd
from web_router_gateway.config.refs import SecretRef
from web_router_gateway.constants import MSG_BAD_TIMEZONE, MSG_BAD_UNPRICED


class RoutingProfile(Section):
    id: Id
    router: str = Field(min_length=1)


class Routing(Section):
    profiles: tuple[RoutingProfile, ...] = ()


class Domains(Section):
    deny: tuple[str, ...] = ()
    allow: tuple[str, ...] = ()


class PolicyRule(Section):
    methods: tuple[str, ...] | None = None
    unpriced: str = "deny"
    max_cost_per_call_usd: Usd | None = None
    domains: Domains = Domains()
    allow_private_networks: bool = False

    @field_validator("unpriced")
    @classmethod
    def _unpriced_is_known(cls, value: str) -> str:
        if value in ("deny", "unmetered"):
            return value
        price = value.removeprefix("flat:")
        try:
            valid = price != value and math.isfinite(float(price)) and float(price) >= 0
        except ValueError:
            valid = False
        if not valid:
            raise ValueError(MSG_BAD_UNPRICED)
        return value


class Policy(Section):
    default: PolicyRule = PolicyRule()


def check_timezone(zone: str) -> str:
    # Not ZoneInfo(zone): a case-insensitive file system loads `utc`, which other hosts then cannot.
    if zone not in available_timezones():
        raise ValueError(MSG_BAD_TIMEZONE.format(zone=zone))
    return zone


class BudgetSettings(Section):
    # Unset, the zone is the one `webrouter-gateway admin timezone` stored, or UTC.
    timezone: str | None = None

    @field_validator("timezone")
    @classmethod
    def _timezone_exists(cls, zone: str | None) -> str | None:
        return None if zone is None else check_timezone(zone)


class Telemetry(Section):
    prometheus: bool = True
    # GET /metrics serves only these read-only tokens; two let one rotate without a gap. None: no metrics.
    scrape_tokens: tuple[SecretRef, ...] = Field(default=(), max_length=2)
