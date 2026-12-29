"""Cloud browser sessions: whether the Gateway opens them, with which vendors, and how many at once."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from web_router.governance.policy import Host
from web_router_gateway.config.base import Section, Usd
from web_router_gateway.config.schema_limits import Cap

BrowserVendor = Literal["steel", "browserbase", "hyperbrowser"]
"""The vendors with a known price per minute and a session limit of their own; nothing else may be named."""


class Captcha(Section):
    """What a session that has its vendor solve CAPTCHAs may open, and what is added to its price for it."""

    # Each covers its subdomains, and is kept as the browser writes it: ``Bücher.de`` as ``xn--bcher-kva.de``.
    sites: tuple[Host, ...] = Field(min_length=1)
    # Charged once a session opens, whether or not a CAPTCHA appears: the Gateway does not read what was solved.
    session_usd: Usd


class Browser(Section):
    enabled: bool = False
    # The first one that the key's credential set holds, and its grant reaches, opens the session.
    vendors: tuple[BrowserVendor, ...] = Field(default=("steel", "browserbase", "hyperbrowser"), min_length=1)
    max_sessions: Cap = 10
    # None: no session solves CAPTCHAs, and agents are not offered it.
    captcha: Captcha | None = None
