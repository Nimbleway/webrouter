"""Who may spend what: credentials, credential sets, lanes, teams and their budgets."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from web_router_gateway.config.base import Id, NotBool, ReadOnlyDict, Section, Usd
from web_router_gateway.config.refs import SecretRef
from web_router_gateway.config.schema_limits import Limit
from web_router_gateway.constants import MSG_VALUES_OR_STORED


class Budget(Section):
    limit_usd: Usd
    period: Literal["day", "week", "month"]


class Credential(Section):
    """One vendor account: each value is a reference to the secret, such as ``api_key: env:TAVILY_API_KEY``.

    With ``stored: true`` instead, the Gateway's database holds the values, encrypted.
    """

    id: Id
    vendor: str = Field(min_length=1)
    values: dict[str, SecretRef] = ReadOnlyDict()
    stored: bool = False

    @field_validator("values")
    @classmethod
    def _values_are_read_only(cls, values: dict[str, str]) -> dict[str, str]:
        # A frozen model still hands out its dict: a read-only view keeps a locked reference locked.
        return ReadOnlyDict(values)

    @model_validator(mode="after")
    def _values_or_stored(self) -> Credential:
        if bool(self.values) == self.stored:
            raise ValueError(MSG_VALUES_OR_STORED)
        return self


class CredentialSet(Section):
    id: Id
    members: tuple[Id, ...] = Field(min_length=1)


class LaneSet(Section):
    """One of a lane's credential sets; its share of the lane's calls is its ``weight`` over the sum of them all."""

    set: Id
    weight: Annotated[int, NotBool, Field(ge=1, le=1000)] = 1


class Lane(Section):
    id: Id
    sets: tuple[LaneSet, ...] = Field(min_length=1)
    limits: Limit = Limit()  # shared by every call of the teams on this lane


class Team(Section):
    id: Id
    lane: Id | None = None
    profile: Id | None = None  # the routing profile its calls run on; none: auto's own order
    budgets: tuple[Budget, ...] = ()
    limits: Limit | None = None
