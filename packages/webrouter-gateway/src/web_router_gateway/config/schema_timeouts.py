"""How long one backend, and one whole call, may take before the Gateway stops waiting."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, model_validator

from web_router_gateway.config.base import NotBool, Section
from web_router_gateway.constants import MSG_VENDOR_TIMEOUT_TOO_LONG

Seconds = Annotated[float, NotBool, Field(gt=0, le=600)]
# A proxy's limit may be far longer than any call: up to a day.
PathSeconds = Annotated[float, NotBool, Field(gt=0, le=86400)]


class VendorSeconds(Section):
    """The most one backend of ``auto`` may take, per method, while another could still answer."""

    # Above the slowest default-mode search and answer that answered in benchmarks/providers/frozen: under 10 seconds.
    search: Seconds = 15.0
    answer: Seconds = 15.0
    # Above the slowest of the nine extracts recorded there that answered, 61 seconds.
    extract: Seconds = 90.0


class Timeouts(Section):
    """Limits for search, extract and answer; a live data run keeps its backend's own."""

    vendor_seconds: VendorSeconds = VendorSeconds()
    # The whole call, its last backend included.
    call_seconds: Seconds = 300.0
    # The shortest idle or total request limit of the client, load balancer and proxy in front of the Gateway.
    # A call sends nothing until it answers, so the path must stay open for all of it. None: nothing in front.
    ingress_seconds: PathSeconds | None = None

    @model_validator(mode="after")
    def _a_fallback_has_time(self) -> Timeouts:
        for method, seconds in self.vendor_seconds.model_dump().items():
            if seconds >= self.call_seconds:
                raise ValueError(MSG_VENDOR_TIMEOUT_TOO_LONG.format(method=method, seconds=seconds))
        return self
