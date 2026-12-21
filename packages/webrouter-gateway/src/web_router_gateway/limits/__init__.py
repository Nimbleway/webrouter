"""Local rate and concurrency limits: a caller's key and team permits, taken before any provider work.

:class:`Admission` takes the permits a :class:`LimitPolicy` names for a :class:`Principal` from a
:class:`PermitStore`; :class:`LocalPermitStore` counts them in this process. A refusal is a
:class:`LimitError` (429, ``concurrency_limited`` or ``rate_limited``), never a budget refusal.
"""

from __future__ import annotations

from web_router_gateway.limits.admission import Admission, LimitPolicy
from web_router_gateway.limits.errors import LimitCode, LimitError
from web_router_gateway.limits.local import LocalPermitStore
from web_router_gateway.limits.store import Permit, PermitStore, Scope

__all__ = [
    "Admission",
    "LimitCode",
    "LimitError",
    "LimitPolicy",
    "LocalPermitStore",
    "Permit",
    "PermitStore",
    "Scope",
]
