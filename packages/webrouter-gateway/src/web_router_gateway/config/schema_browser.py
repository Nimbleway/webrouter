"""Cloud browser sessions: whether the Gateway opens them, with which vendors, and how many at once."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from web_router_gateway.config.base import Section
from web_router_gateway.config.schema_limits import Cap

BrowserVendor = Literal["steel", "browserbase", "hyperbrowser"]
"""The vendors with a known price per minute and a session limit of their own; nothing else may be named."""


class Browser(Section):
    enabled: bool = False
    # The first one that the key's credential set holds, and its grant reaches, opens the session.
    vendors: tuple[BrowserVendor, ...] = Field(default=("steel", "browserbase", "hyperbrowser"), min_length=1)
    max_sessions: Cap = 10
    max_sessions_per_key: Cap = 1  # and never past max_sessions, which counts every key's
