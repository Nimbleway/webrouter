"""Join the fake vendor's books to the Gateway's ledger, one logical call at a time, and list what is wrong.

A logical call is one query, its *subject*, sent by one key, possibly under several request ids (a retry, a
restarted process). Its trace pairs every vendor attempt booked for that subject (the vendor's attempt id, fate and
charge) with every hold taken for it (state, amount charged and the spend events that charged it):
the request's own hold and one ``<request id>:<n>`` per fallback attempt.

:func:`violations` checks four things over the traces. A vendor call outside the key's grant or credential set is
*forbidden*. One backend accepting it twice, or holds billed from more than one dispatch, is a *double debit*;
a hold recovered at its estimate counts as billed once verification finds the vendor charged for it.
A charge below what the vendor confirmed is *dropped spend*. A hold still open is *left open*.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, func, or_, select

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider.ledger import Call
from tests.gateway.accounting.audit import audit
from tests.gateway.accounting.db import Db
from tests.gateway.integration.conftest import Rig
from web_router_gateway.auth import Principal
from web_router_gateway.budgets import settled_micros
from web_router_gateway.storage.models import budget_reservations as holds
from web_router_gateway.storage.models import spend_events

BILLED = ("settle", "verify")
Allowed = Mapping[str, tuple[frozenset[str] | None, frozenset[str]]]
"""Each key id's backends it may reach (``None``: any) and the credential aliases it may carry."""


@dataclass(frozen=True)
class Held:
    """One hold of a logical call, as the ledger ends up with it: ``id`` is its request id, or ``<request id>:<n>``."""

    id: str
    state: str
    charged_micros: int
    assumed: bool
    events: tuple[str, ...]

    @property
    def billed(self) -> bool:
        """Settled by its dispatch, or recovered and then verified as charged by the vendor."""
        return "settle" in self.events and (not self.assumed or self.charged_micros > 0)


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


def replay(vendor: FakeVendor, calls: Iterable[Mapping[str, Any]]) -> int:
    """Book another process's vendor calls in ``vendor``'s ledger; returns what the vendor billed for them."""
    calls = list(calls)
    for call in calls:
        step = Step(call["fate"], call["charge_usd"])
        vendor.ledger.book(call["provider"], call["method"], call["alias"], call["subject"], step)
    return sum(micros(call["charge_usd"]) for call in calls)


def _held(engine: Engine, request_id: str) -> list[Held]:
    mine = or_(holds.c.id == request_id, holds.c.id.startswith(f"{request_id}:", autoescape=True))
    with engine.connect() as connection, connection.begin():
        found = connection.execute(select(holds).where(mine).order_by(holds.c.id)).all()
        rows = connection.execute(
            select(spend_events.c.reservation_id, spend_events.c.kind, func.coalesce(spend_events.c.amount_micros, 0))
            .where(spend_events.c.reservation_id.in_([hold.id for hold in found]))
            .order_by(spend_events.c.occurred_at_ms, spend_events.c.kind)
        ).all()
    return [
        Held(
            hold.id,
            str(hold.state),
            sum(int(amount) for rid, kind, amount in rows if rid == hold.id and kind in BILLED),
            bool(hold.assumed),
            tuple(str(kind) for rid, kind, _ in rows if rid == hold.id),
        )
        for hold in found
    ]


def traces(booked: Sequence[Call], engine: Engine, calls: Mapping[str, tuple[str, Iterable[str]]]) -> list[Trace]:
    """``booked`` is the vendor's books; ``calls`` maps each subject to its key id and the request ids that held.

    A vendor call booked for a subject no test sent fails at once: nothing could account for it.
    """
    stray = {call.subject for call in booked} - set(calls)
    assert not stray, f"vendor calls no test sent: {sorted(stray)}"
    built = []
    for subject, (key_id, request_ids) in calls.items():
        mine = tuple(call for call in booked if call.subject == subject)
        held = tuple(found for rid in request_ids for found in _held(engine, rid))
        built.append(Trace(subject, key_id, mine, held))
    return built


def violations(found: Iterable[Trace], allowed: Allowed) -> list[str]:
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
        if len({h.id.partition(":")[0] for h in trace.holds if h.billed}) > 1:
            problems.append(f"{trace.subject}: billed from more than one dispatch")
        if trace.charged_micros < trace.confirmed_micros:
            problems.append(f"{trace.subject}: charged {trace.charged_micros} < confirmed {trace.confirmed_micros}")
        problems.extend(f"{trace.subject}: hold {h.id} left open" for h in trace.holds if h.state == "held")
    return problems


def checked(rig: Rig, vendor: FakeVendor, allowed: Allowed, subject: str, key: Principal, ids: Iterable[str]) -> Trace:
    """One logical call's trace, after asserting it and the whole ledger hold every invariant."""
    (trace,) = traces(vendor.ledger.calls, rig.engine, {subject: (key.kid, ids)})
    assert violations([trace], allowed) == []
    assert ledger_problems(rig.engine) == []
    return trace


def ledger_problems(engine: Engine) -> list[str]:
    """Every window and outbox invariant of :func:`tests.gateway.accounting.audit.audit` that fails."""
    db = Db(engine.connect())
    try:
        return audit(db)
    finally:
        db.close()
