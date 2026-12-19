"""An allowlisted projection of the library's decision record onto a :class:`CallRecord`.

Only identifiers, codes, timing and estimates are read: the decision id, router, preference,
answering position, router time and timeout, the selected backend, and each attempt's backend,
mode, outcome, error class, latency and estimate. ``prompt_sha256``, ``params``, ``reason``,
``params_reason``, ``excluded``, ``dropped`` and ``ignored`` are never read. A value that is not
the shape its column needs is dropped rather than refused, so a library record never blocks a
settlement. Add the request's own ids with :func:`dataclasses.replace`.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from decimal import Decimal

from web_router import DecisionRecord
from web_router_gateway.budgets import estimate_micros
from web_router_gateway.storage.events.clean import code, identifier, kept
from web_router_gateway.storage.events.records import AttemptRecord, CallRecord

UNCLASSIFIED = "unclassified"
"""The backend or error class of an attempt whose recorded one is not a plain code."""
ANSWERED, FAILED, EMPTY = "answered", "failed", "empty"


def project(decision: DecisionRecord) -> CallRecord:
    selected = _selected(decision)
    backend, mode = _backend(selected) if selected else (None, None)
    return CallRecord(
        decision_id=kept(identifier, decision.decision_id),
        router=kept(code, decision.router),
        prefer=kept(code, decision.prefer),
        selected_backend=backend,
        selected_mode=mode,
        answered_position=decision.ran if selected else None,
        estimated_micros=_micros(decision.estimated_cost_usd),
        router_ms=_ms(decision.router_ms),
        router_timeout=decision.router_timeout,
        attempts=_attempts(decision, answered=selected is not None),
    )


def _selected(decision: DecisionRecord) -> str | None:
    """The candidate that answered; ``None`` when nothing did."""
    merged, ran = decision.merged or [], decision.ran
    return merged[ran] if ran is not None and 0 <= ran < len(merged) else None


def _backend(candidate: str, mode: str | None = None) -> tuple[str, str | None]:
    """``tool:provider[:mode]`` to its provider and mode, each a plain code or dropped."""
    parts = candidate.split(":")
    provider = parts[1] if len(parts) > 1 else parts[0]
    mode = mode or (parts[2] if len(parts) > 2 else None)
    return kept(code, provider) or UNCLASSIFIED, kept(code, mode)


def _attempts(decision: DecisionRecord, *, answered: bool) -> tuple[AttemptRecord, ...]:
    """Each attempt in order: the last one answered when the call did; the rest failed or came back empty."""
    passed: defaultdict[str, deque[str | None]] = defaultdict(deque)
    for hop in decision.hops or []:
        passed[hop.id].append(hop.error)
    tried = decision.attempts or []
    records = []
    for n, attempt in enumerate(tried):
        provider, mode = _backend(attempt.id, attempt.mode)
        error = passed[attempt.id].popleft() if passed[attempt.id] else None
        if answered and n == len(tried) - 1:
            outcome, error_class = ANSWERED, None
        else:
            outcome = FAILED if error is not None else EMPTY
            error_class = None if error is None else kept(identifier, error) or UNCLASSIFIED
        estimate = _micros(attempt.est_cost_usd)
        latency = _ms(None if attempt.seconds is None else attempt.seconds * 1000)
        records.append(AttemptRecord(provider, outcome, mode, None, error_class, latency, estimate))
    return tuple(records)


def _micros(dollars: float | None) -> int | None:
    if dollars is None or not math.isfinite(dollars) or dollars < 0:
        return None
    return estimate_micros(Decimal(str(dollars)))


def _ms(value: float | None) -> int | None:
    if value is None or not math.isfinite(value) or value < 0:
        return None
    return round(value)
