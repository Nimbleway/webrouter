"""Browser sessions: whether the Gateway opens them, on which vendors or workers, and how many at once."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from web_router_gateway.auth.keys import KID_CHARS
from web_router_gateway.browser_worker.constants import TLS_DIR
from web_router_gateway.config.base import NotBool, Section, Usd
from web_router_gateway.config.schema_limits import Cap
from web_router_gateway.constants import MSG_BROWSER_WORKERS

BrowserVendor = Literal["steel", "browserbase", "hyperbrowser", "workers"]
"""The vendors with a known price per minute and a session limit of their own, and the operator's own workers."""
WORKERS = "workers"

Site = Annotated[str, StringConstraints(pattern=r"^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]$")]
"""A lowercase domain name, an international one in its ``xn--`` form; it covers its subdomains."""


class Captcha(Section):
    """What a session that has its vendor solve CAPTCHAs may open, and what is added to its price for it."""

    sites: tuple[Site, ...] = Field(min_length=1)
    # Charged once a session opens, whether or not a CAPTCHA appears: the Gateway does not read what was solved.
    session_usd: Usd


KeyId = Annotated[str, StringConstraints(pattern=rf"^[a-z2-7]{{{KID_CHARS}}}$")]
"""The part of a key after ``wrk_``, which is no secret and which a rotation keeps."""

HostName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]([a-z0-9._-]*[a-z0-9])?$")]


class Workers(Section):
    """The browser workers this Gateway sends sessions to."""

    # The host name of each, which its certificate must carry.
    addresses: tuple[HostName, ...] = Field(min_length=1)
    # The folder with this Gateway's client certificate and the CA that signed the workers'.
    certificates: str = str(TLS_DIR)
    # What a minute of a session is charged against budgets.
    minute_usd: Usd


class Browser(Section):
    enabled: bool = False
    # The first one that the key's credential set holds, and its grant reaches, opens the session.
    vendors: tuple[BrowserVendor, ...] = Field(default=("steel", "browserbase", "hyperbrowser"), min_length=1)
    max_sessions: Cap = 10
    max_sessions_per_key: Cap = 1  # and never past max_sessions, which counts every key's
    # The longest a session may live. An idle one is closed sooner.
    max_minutes: Annotated[int, NotBool, Field(ge=1, le=60)] = 10
    # None: one team's keys may hold them all.
    max_sessions_per_team: Cap | None = None
    # The keys whose holder may take a session of another key of their team over from its agent.
    takeover_keys: tuple[KeyId, ...] = ()
    # Needed when, and only when, vendors names "workers".
    workers: Workers | None = None
    # None: no session solves CAPTCHAs, and agents are not offered it.
    captcha: Captcha | None = None

    @model_validator(mode="after")
    def _workers_are_named_and_described(self) -> Browser:
        if (WORKERS in self.vendors) != (self.workers is not None):
            raise ValueError(MSG_BROWSER_WORKERS)
        return self
