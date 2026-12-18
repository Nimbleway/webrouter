"""Durable budget windows: reserve before dispatch, settle once, recover orphans.

Money is integer micro-dollars. :func:`reserve` locks every window a request draws on and
holds its whole fallback chain's worst case, or refuses with 402 (spent) or 429 (held, with
Retry-After). :func:`settle` and :func:`release` change a hold's state once and move the money
into the windows it was taken in; :func:`recover_orphans` charges expired holds at their
estimate, and :func:`post_verified` corrects such a charge once. A :data:`SpendSink` records
each posting in the same transaction.
"""

from __future__ import annotations

from web_router_gateway.budgets.events import SpendEvent, SpendKind, SpendSink
from web_router_gateway.budgets.money import estimate_micros, settled_micros
from web_router_gateway.budgets.outcomes import Admission, Outcome, Refusal, refusal
from web_router_gateway.budgets.recovery import ORPHAN_GRACE_SECONDS, post_verified, recover_orphans
from web_router_gateway.budgets.reserve import reserve
from web_router_gateway.budgets.settle import release, renew, settle
from web_router_gateway.budgets.strategy import HoldStrategy, WholeChainHold
from web_router_gateway.budgets.windows import Window, ensure_window

__all__ = [
    "ORPHAN_GRACE_SECONDS",
    "Admission",
    "HoldStrategy",
    "Outcome",
    "Refusal",
    "SpendEvent",
    "SpendKind",
    "SpendSink",
    "WholeChainHold",
    "Window",
    "ensure_window",
    "estimate_micros",
    "post_verified",
    "recover_orphans",
    "refusal",
    "release",
    "renew",
    "reserve",
    "settle",
    "settled_micros",
]
