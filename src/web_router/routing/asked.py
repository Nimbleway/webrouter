"""What a routed call hands its router, kept together until the answer is merged."""

from __future__ import annotations

from dataclasses import dataclass

from web_router.routing.candidates import CandidateSet
from web_router.routing.contract import RouteRequest
from web_router.routing.invoke import AttachedRouter


@dataclass(frozen=True)
class Asked:
    """A call a router is asked about: the router, what it is shown, and the candidates behind that."""

    router: AttachedRouter
    req: RouteRequest
    found: CandidateSet
