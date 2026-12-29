"""How calls are routed and governed: routing profiles, policy, budget behaviour and telemetry."""

from __future__ import annotations

import math
from zoneinfo import available_timezones

from pydantic import Field, JsonValue, field_validator, model_validator

from web_router_gateway.config.base import Id, Section, Usd
from web_router_gateway.config.refs import SecretRef
from web_router_gateway.config.routers import profile_problem
from web_router_gateway.constants import (
    MSG_BAD_TIMEZONE,
    MSG_BAD_UNPRICED,
    MSG_PROFILE_KEY_OPTION,
)


class RoutingProfile(Section):
    """A named router: its name, its ``router_config`` as ``options``, and a reference to the decider's key."""

    id: Id
    router: str = Field(min_length=1)
    options: dict[str, JsonValue] = Field(default_factory=dict)
    secret: SecretRef | None = None

    @field_validator("options")
    @classmethod
    def _no_key_in_options(cls, options: dict[str, JsonValue]) -> dict[str, JsonValue]:
        if _KEY_OPTIONS & _keys_in(options):
            raise ValueError(MSG_PROFILE_KEY_OPTION)
        return options


class Routing(Section):
    profiles: tuple[RoutingProfile, ...] = ()
    external_routers: bool = False  # off: no profile may use a router that asks an outside service

    @model_validator(mode="after")
    def _profiles_build(self) -> Routing:
        for profile in self.profiles:
            secret, external = profile.secret is not None, self.external_routers
            problem = profile_problem(profile.id, profile.router, profile.options, secret=secret, external=external)
            if problem is not None:
                raise ValueError(problem.format(id=profile.id))
        return self


_KEY_OPTIONS = frozenset({"api_key", "api_key_env"})


def _keys_in(value: JsonValue) -> set[str]:
    """Every mapping key anywhere in ``value``, a fallback's nested members included."""
    if isinstance(value, dict):
        return set(value).union(*(_keys_in(one) for one in value.values()))
    if isinstance(value, list):
        return set().union(*(_keys_in(one) for one in value))
    return set()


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
        raise ValueError(MSG_BAD_TIMEZONE)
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
