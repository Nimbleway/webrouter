"""Who may spend what: credentials, credential sets, lanes, teams and their budgets."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator

from web_router_gateway.config.base import Id, Section
from web_router_gateway.config.refs import SecretRef
from web_router_gateway.config.schema_limits import Limit
from web_router_gateway.constants import MSG_BAD_ALERT


class Budget(Section):
    limit_usd: float = Field(gt=0, allow_inf_nan=False)
    period: Literal["day", "week", "month"]
    alerts: tuple[float, ...] = ()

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


class CredentialSet(Section):
    id: Id
    members: tuple[Id, ...] = Field(min_length=1)


class LaneSet(Section):
    set: Id
    weight: int = Field(default=1, ge=1)


class Lane(Section):
    id: Id
    sets: tuple[LaneSet, ...] = Field(min_length=1)
    max_concurrency: int | None = Field(default=None, ge=1)
    rpm: int | None = Field(default=None, ge=1)


class Team(Section):
    id: Id
    lane: Id | None = None
    budgets: tuple[Budget, ...] = ()
    limits: Limit | None = None
