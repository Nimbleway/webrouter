"""Durable budget windows: reserve before dispatch, settle once, recover orphans.

Money is integer micro-dollars. :func:`reserve` locks every window a request draws on and
holds the attempt about to run, or refuses with 402 (spent) or 429 (held, with
Retry-After). :func:`settle` and :func:`release` change a hold's state once and move the money
into the windows it was taken in; :func:`recover_orphans` charges expired holds at their
estimate, and :func:`post_verified`, or a late settle or release, corrects such a charge once.
A :data:`SpendSink` records each posting in the same transaction.
"""

from __future__ import annotations

from web_router_gateway.budgets.events import SpendEvent, SpendKind, SpendSink
from web_router_gateway.budgets.money import estimate_micros, settled_micros
from web_router_gateway.budgets.outcomes import Admission, Outcome, Refusal, refusal
from web_router_gateway.budgets.recovery import ORPHAN_GRACE_SECONDS, recover_orphans
from web_router_gateway.budgets.reserve import grow, reserve
from web_router_gateway.budgets.settle import post_verified, release, renew, settle
from web_router_gateway.budgets.strategy import HoldStrategy, PerAttemptHold
from web_router_gateway.budgets.windows import Window, ensure_window

__all__ = [
    "ORPHAN_GRACE_SECONDS",
    "Admission",
    "HoldStrategy",
    "Outcome",
    "PerAttemptHold",
    "Refusal",
    "SpendEvent",
    "SpendKind",
    "SpendSink",
    "Window",
    "ensure_window",
    "estimate_micros",
    "grow",
    "post_verified",
    "recover_orphans",
    "refusal",
    "release",
    "renew",
    "reserve",
    "settle",
    "settled_micros",
]
