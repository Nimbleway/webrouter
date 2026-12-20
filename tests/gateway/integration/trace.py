"""Join the fake vendor's books to the Gateway's ledger, one logical call at a time, and list what is wrong.

A logical call is one query, its *subject*, sent by one key, possibly under several request ids (a retry, a
restarted process). Its trace pairs every vendor attempt booked for that subject (the vendor's attempt id, fate and
charge) with every hold taken for it (state, amount held, amount charged and the spend events that charged it).

:func:`violations` checks four things over the traces. A vendor call outside the key's grant or credential set is
*forbidden*. One backend accepting it twice, or more than one hold billed from a dispatch, is a *double debit*.
A charge below what the vendor confirmed is *dropped spend*. A hold still open is *left open*.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import Engine, func, select

from tests.fixtures.fake_provider.ledger import Call
from tests.gateway.accounting.audit import audit
from tests.gateway.accounting.db import Db
from web_router_gateway.budgets import settled_micros
from web_router_gateway.storage.models import budget_reservations as holds
from web_router_gateway.storage.models import spend_events

BILLED = ("settle", "verify")


@dataclass(frozen=True)
class Held:
    """One hold of a logical call, as the ledger ends up with it."""

    request_id: str
    state: str
    held_micros: int
    charged_micros: int
    assumed: bool
    events: tuple[str, ...]


@dataclass(frozen=True)
class Trace:
    """One logical call: who sent it, what the vendor booked for it, and what the Gateway held and charged."""

    subject: str
    key_id: str
    vendor: tuple[Call, ...]
    holds: tuple[Held, ...]

    @property
    def confirmed_micros(self) -> int:
        """What the vendor says it billed for this subject."""
        return sum(micros(call.charge_usd) for call in self.vendor)

    @property
    def charged_micros(self) -> int:
        return sum(held.charged_micros for held in self.holds)


def micros(usd: float) -> int:
    return settled_micros(Decimal(str(usd)))


def _held(engine: Engine, request_id: str) -> Held | None:
    with engine.connect() as connection, connection.begin():
        found = connection.execute(select(holds).where(holds.c.id == request_id)).first()
        if found is None:
            return None
        rows = connection.execute(
            select(spend_events.c.kind, func.coalesce(spend_events.c.amount_micros, 0))
            .where(spend_events.c.reservation_id == request_id)
            .order_by(spend_events.c.occurred_at_ms, spend_events.c.kind)
        ).all()
    charged = sum(int(amount) for kind, amount in rows if kind in BILLED)
    state, amount = str(found.state), int(found.amount_micros)
    events = tuple(str(kind) for kind, _ in rows)
    return Held(request_id, state, amount, charged, bool(found.assumed), events)


def traces(booked: Sequence[Call], engine: Engine, calls: Mapping[str, tuple[str, Iterable[str]]]) -> list[Trace]:
    """``booked`` is the vendor's books; ``calls`` maps each subject to its key id and the request ids that held."""
    built = []
    for subject, (key_id, request_ids) in calls.items():
        mine = tuple(call for call in booked if call.subject == subject)
        held = tuple(found for found in (_held(engine, rid) for rid in request_ids) if found is not None)
        built.append(Trace(subject, key_id, mine, held))
    return built


def violations(
    found: Iterable[Trace], allowed: Mapping[str, tuple[frozenset[str] | None, frozenset[str]]]
) -> list[str]:
    """``allowed`` maps each key id to the backends it may reach (``None``: any) and the aliases it may carry."""
    problems = []
    for trace in found:
        providers, aliases = allowed[trace.key_id]
        for call in trace.vendor:
            if (providers is not None and call.provider not in providers) or call.alias not in aliases:
                problems.append(f"{trace.subject}: forbidden call {call.attempt_id} to {call.provider} as {call.alias}")
        accepted = [call.provider for call in trace.vendor if call.fate in ("ok", "lost")]
        if len(accepted) != len(set(accepted)):
            problems.append(f"{trace.subject}: one backend accepted it more than once")
        if any(h.events.count("settle") > 1 for h in trace.holds):
            problems.append(f"{trace.subject}: one hold settled more than once")
        if sum("settle" in h.events and not h.assumed for h in trace.holds) > 1:
            problems.append(f"{trace.subject}: billed from more than one dispatch")
        if trace.charged_micros < trace.confirmed_micros:
            problems.append(f"{trace.subject}: charged {trace.charged_micros} < confirmed {trace.confirmed_micros}")
        problems.extend(f"{trace.subject}: hold {h.request_id} left open" for h in trace.holds if h.state == "held")
    return problems


def ledger_problems(engine: Engine) -> list[str]:
    """Every window and outbox invariant of :func:`tests.gateway.accounting.audit.audit` that fails."""
    db = Db(engine.connect())
    try:
        return audit(db)
    finally:
        db.close()
