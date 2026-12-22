"""Paid-call deduplication: an ``Idempotency-Key`` is claimed in SQL before any provider is called.

:class:`ClaimStore` claims a key for one virtual key and operation, bound to an HMAC of the inputs;
:func:`paid_call` runs one call under its claim; :class:`RequestStatusApp` serves the owner-only
``GET /v1/requests/{id}``. A retry never pays twice: in-flight work answers 409
``request_in_progress``, finished work 409 ``already_completed``, work whose outcome was lost 409
``outcome_uncertain``, and changed inputs 422 ``idempotency_conflict``. Response bodies are never kept.
"""

from __future__ import annotations

from web_router_gateway.requests.digest import RequestDigester
from web_router_gateway.requests.errors import ClaimCode, ClaimError, NotSent
from web_router_gateway.requests.guard import paid_call, renew_every
from web_router_gateway.requests.states import Claim, ClaimState
from web_router_gateway.requests.status import RequestStatus, RequestStatusApp, read_status
from web_router_gateway.requests.store import MIN_RETENTION, ClaimStore, Timing

__all__ = [
    "MIN_RETENTION",
    "Claim",
    "ClaimCode",
    "ClaimError",
    "ClaimState",
    "ClaimStore",
    "NotSent",
    "RequestDigester",
    "RequestStatus",
    "RequestStatusApp",
    "Timing",
    "paid_call",
    "read_status",
    "renew_every",
]
