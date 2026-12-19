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
from web_router_gateway.storage.events.clean import BIGINT_MAX, code, identifier, kept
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
        attempts=_attempts(decision, selected),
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


def _attempts(decision: DecisionRecord, selected: str | None) -> tuple[AttemptRecord, ...]:
    """Each attempt in order: the one that answered, and the rest failed or came back empty."""
    tried = decision.attempts or []
    ids = [attempt.id for attempt in tried]
    passed: defaultdict[str, deque[str | None]] = defaultdict(deque)
    for hop_id, error in _hops(decision, ids):
        passed[hop_id].append(error)
    answering = _answering(ids, selected, passed)
    records = []
    for n, attempt in enumerate(tried):
        provider, mode = _backend(attempt.id, attempt.mode)
        if n == answering:
            outcome, error_class = ANSWERED, None
        else:
            error = passed[attempt.id].popleft() if passed[attempt.id] else None
            outcome = FAILED if error is not None else EMPTY
            error_class = None if error is None else kept(identifier, error) or UNCLASSIFIED
        estimate = _micros(attempt.est_cost_usd)
        latency = _ms(None if attempt.seconds is None else attempt.seconds * 1000)
        records.append(AttemptRecord(provider, outcome, mode, None, error_class, latency, estimate))
    return tuple(records)


def _answering(ids: list[str], selected: str | None, passed: defaultdict[str, deque[str | None]]) -> int | None:
    """The attempt whose answer was returned, as the library picks it.

    The last attempt when it is the answering candidate; else the held empty answer the call moved past,
    which is the candidate's first attempt that did not fail. The answering attempt has no hop of its own.
    """
    if selected is None or not ids:
        return None
    if ids[-1] == selected:
        return len(ids) - 1
    errors = iter(passed.get(selected, ()))
    return next((n for n, each in enumerate(ids) if each == selected and next(errors, None) is None), len(ids) - 1)


def _hops(decision: DecisionRecord, ids: list[str]) -> list[tuple[str, str | None]]:
    """Each hop's candidate and error, in order.

    A hop that started takes the next attempt's place. A failure names its backend without the mode,
    and the mode's attempt then passes as an empty hop right after it: when the failure's place is not
    an attempt of the bare backend, the two are one failed attempt. A skip, whose reason is free text,
    never started and takes no place.
    """
    hops: list[tuple[str, str | None]] = []
    place, prev_place = 0, None
    for hop in decision.hops or []:
        if hops and hop.error is None and _shadows(hops[-1], hop.id, ids, prev_place):
            hops[-1] = (hop.id, hops[-1][1])
            continue
        hops.append((hop.id, hop.error))
        prev_place = place if hop.error is None or _failed(hop.error) else None
        place += prev_place is not None
    return hops


def _shadows(prev: tuple[str, str | None], mode_id: str, ids: list[str], place: int | None) -> bool:
    """Whether ``prev`` is a mode attempt's failure under its bare backend, not a bare attempt's own."""
    owned = place is not None and place < len(ids) and ids[place] == prev[0]
    return _failed(prev[1]) and mode_id.startswith(prev[0] + ":") and not owned


def _failed(error: str | None) -> bool:
    """Whether a hop's error is a failure code (a status, ``hop_code`` or error class), not a skip reason."""
    return kept(identifier, error) is not None


def _micros(dollars: float | None) -> int | None:
    if dollars is None or not math.isfinite(dollars) or dollars < 0:
        return None
    micros = estimate_micros(Decimal(str(dollars)))
    return micros if micros <= BIGINT_MAX else None


def _ms(value: float | None) -> int | None:
    if value is None or not math.isfinite(value) or value < 0 or value > BIGINT_MAX:
        return None
    return round(value)
