"""How much one key, and one team, may run at once and per minute before the Gateway refuses with 429."""

from __future__ import annotations

from pydantic import Field

from web_router_gateway.config.base import Section


class Limit(Section):
    """Calls in flight at once, and calls started per rolling minute; ``None`` leaves that side open."""

    max_concurrency: int | None = Field(default=None, ge=1)
    rpm: int | None = Field(default=None, ge=1)


class Limits(Section):
    """The default limit for each virtual key and for each team; a team's own ``limits`` replace ``team``."""

    key: Limit = Limit()
    team: Limit = Limit()
    # How long a call waits for a concurrency slot before it is refused; 0 refuses at once.
    wait_seconds: float = Field(default=0.0, ge=0, le=60, allow_inf_nan=False)
