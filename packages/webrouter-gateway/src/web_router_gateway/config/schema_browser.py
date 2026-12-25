"""Cloud browser sessions: whether the Gateway opens them, with which vendors, and how many at once."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from web_router_gateway.config.base import Section, Usd
from web_router_gateway.config.schema_limits import Cap

BrowserVendor = Literal["steel", "browserbase", "hyperbrowser"]
"""The vendors with a known price per minute and a session limit of their own; nothing else may be named."""

Site = Annotated[str, StringConstraints(pattern=r"^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]$")]
"""A lowercase domain name, an international one in its ``xn--`` form; it covers its subdomains."""


class Captcha(Section):
    """What a session that has its vendor solve CAPTCHAs may open, and what is added to its price for it."""

    sites: tuple[Site, ...] = Field(min_length=1)
    # Charged once a session opens, whether or not a CAPTCHA appears: the Gateway does not read what was solved.
    session_usd: Usd


class Browser(Section):
    enabled: bool = False
    # The first one that the key's credential set holds, and its grant reaches, opens the session.
    vendors: tuple[BrowserVendor, ...] = Field(default=("steel", "browserbase", "hyperbrowser"), min_length=1)
    max_sessions: Cap = 10
    # None: no session solves CAPTCHAs, and agents are not offered it.
    captcha: Captcha | None = None
