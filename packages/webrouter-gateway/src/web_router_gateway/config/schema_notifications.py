"""Where budget alerts go, and at which percentages of a budget they are sent."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from web_router_gateway.config.base import Id, NotBool, Section
from web_router_gateway.config.refs import SecretRef


class Destination(Section):
    """One place alerts are posted to. Its address can hold a secret, so it is a reference."""

    id: Id
    kind: Literal["slack", "webhook"]
    url: SecretRef


class Notifications(Section):
    percents: tuple[Annotated[int, NotBool, Field(ge=1, le=100)], ...] = Field(default=(50, 80, 100), min_length=1)
    destinations: tuple[Destination, ...] = ()
