"""How much one key, one team and one lane may run at once and per minute before the Gateway refuses with 429."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from web_router_gateway.config.base import NotBool, Section

Cap = Annotated[int, NotBool, Field(ge=1)]


class Limit(Section):
    """Calls in flight at once, and calls started per rolling minute; ``None`` leaves that side open."""

    max_concurrency: Cap | None = None
    rpm: Cap | None = None


class Limits(Section):
    """Default limits per virtual key and per team; a team's own ``limits`` that set anything replace ``team``."""

    key: Limit = Limit()
    team: Limit = Limit()
    # How long a call waits for a concurrency slot before it is refused; 0 refuses at once.
    wait_seconds: Annotated[float, NotBool, Field(ge=0, le=60, allow_inf_nan=False)] = 0.0
