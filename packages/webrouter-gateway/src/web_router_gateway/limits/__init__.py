"""Local rate and concurrency limits: a caller's key, team and lane permits, taken before any provider work.

:class:`Limiter` takes the permits a :class:`LimitPolicy` names for a :class:`Principal` from a
:class:`LocalPermitStore`, which counts them in this process. A refusal is a
:class:`LimitError` (429, ``concurrency_limited``, ``lane_saturated`` or ``rate_limited``), never a budget refusal.
"""

from __future__ import annotations

from web_router_gateway.limits.errors import LimitCode, LimitError
from web_router_gateway.limits.limiter import Limiter, LimitPolicy
from web_router_gateway.limits.local import LocalPermitStore
from web_router_gateway.limits.store import Permit, Scope

__all__ = [
    "LimitCode",
    "LimitError",
    "LimitPolicy",
    "Limiter",
    "LocalPermitStore",
    "Permit",
    "Scope",
]
