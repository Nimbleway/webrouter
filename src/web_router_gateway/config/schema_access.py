"""Who may spend what: credentials, credential sets, lanes, teams and their budgets."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator

from web_router_gateway.config.base import Count, Fraction, Id, ReadOnlyDict, Section, Usd
from web_router_gateway.config.refs import SecretRef
from web_router_gateway.constants import MSG_BAD_ALERT


class Budget(Section):
    limit_usd: Usd
    period: Literal["day", "week", "month"]
    alerts: tuple[Fraction, ...] = ()

    @field_validator("alerts")
    @classmethod
    def _alerts_are_fractions(cls, alerts: tuple[float, ...]) -> tuple[float, ...]:
        if any(not 0 < share <= 1 for share in alerts):
            raise ValueError(MSG_BAD_ALERT)
        return alerts


class Credential(Section):
    """One vendor account: each value is a reference to the secret, such as ``api_key: env:TAVILY_API_KEY``."""

    id: Id
    vendor: str = Field(min_length=1)
    values: dict[str, SecretRef] = Field(min_length=1)
    budget: Budget | None = None

    @field_validator("values")
    @classmethod
    def _values_are_read_only(cls, values: dict[str, str]) -> dict[str, str]:
        # A frozen model still hands out its dict: a read-only view keeps a locked reference locked.
        return ReadOnlyDict(values)


class CredentialSet(Section):
    id: Id
    members: tuple[Id, ...] = Field(min_length=1)


class LaneSet(Section):
    set: Id
    weight: Count = 1


class Lane(Section):
    id: Id
    sets: tuple[LaneSet, ...] = Field(min_length=1)
    max_concurrency: Count | None = None
    rpm: Count | None = None


class Team(Section):
    id: Id
    lane: Id | None = None
    budgets: tuple[Budget, ...] = ()
