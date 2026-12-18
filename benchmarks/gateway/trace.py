"""Cost and fallback traces: what each call's attempts will do, fixed before a run so both strategies replay the same.

A trace lists calls. Each call walks one chain of fake backends and stops at the
first that answers. Every attempt carries its list price (what a hold is sized
from), what the vendor actually bills, how long it takes and how it ends. The
same seed always gives the same trace.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from decimal import Decimal

from tests.fixtures.fake_provider import Step
from tests.gateway.accounting.schema import estimate_micros, settled_micros

CHAIN = ("vendor-a", "vendor-b", "vendor-c")
FATES = (("ok", 0.80), ("fail", 0.10), ("disconnect", 0.05), ("lost", 0.05))
"""How often an attempt ends each way: a refusal, a drop before acceptance, a drop after the vendor billed."""


@dataclass(frozen=True)
class Attempt:
    provider: str
    fate: str
    estimate_micros: int
    """The list price a hold is sized from, rounded up."""
    actual_usd: float
    """What the vendor bills when it accepts the work (``ok`` or ``lost``)."""
    delay_s: float

    def step(self) -> Step:
        """The fake vendor's scripted step for this attempt."""
        if self.fate == "ok":
            return Step.ok(self.actual_usd, delay_s=self.delay_s)
        if self.fate == "lost":
            return Step.lost(self.actual_usd, delay_s=self.delay_s)
        if self.fate == "disconnect":
            return Step.disconnect(delay_s=self.delay_s)
        return Step.fail(503, delay_s=self.delay_s)


@dataclass(frozen=True)
class Call:
    subject: str
    """The query: unique per call, so the vendor knows which planned attempt it is serving."""
    attempts: tuple[Attempt, ...]


@dataclass(frozen=True)
class Profile:
    """One price setting: each backend's list price, and what share of it the vendor really bills."""

    name: str
    price_usd: str
    actual_share: tuple[float, float]


PROFILES = {
    "accurate": Profile("accurate", "0.005", (0.8, 1.0)),
    "pessimistic": Profile("pessimistic", "0.50", (0.02, 0.02)),
}
"""``pessimistic`` is the $0.50 hold that bills $0.01."""


@dataclass(frozen=True)
class Trace:
    name: str
    chain: tuple[str, ...]
    prices: dict[str, int]
    """Each backend's list price in micro-dollars."""
    calls: tuple[Call, ...]

    def chain_estimate(self) -> int:
        """A whole-chain hold: every backend in the chain could bill, so their prices add up."""
        return sum(self.prices[name] for name in self.chain)

    def owed_micros(self) -> int:
        """What the gateway books over the whole trace if it refuses nothing.

        An answer costs what it bills; a refusal nothing; a dropped connection the estimate, billed or not.
        """
        return sum(owed(a) for c in self.calls for a in c.attempts)


def owed(attempt: Attempt) -> int:
    if attempt.fate == "ok":
        return settled_micros(Decimal(str(attempt.actual_usd)))
    return 0 if attempt.fate == "fail" else attempt.estimate_micros


def _attempts(rng: random.Random, profile: Profile, latency_s: float) -> tuple[Attempt, ...]:
    price = Decimal(profile.price_usd)
    out = []
    for provider in CHAIN:
        fate = rng.choices([f for f, _ in FATES], weights=[w for _, w in FATES])[0]
        share = rng.uniform(*profile.actual_share)
        actual = float((price * Decimal(str(round(share, 4)))).quantize(Decimal("0.000001")))
        delay = latency_s * rng.uniform(0.5, 1.5)
        out.append(Attempt(provider, fate, estimate_micros(price), actual, round(delay, 4)))
        if fate == "ok":
            break
    return tuple(out)


def generate(profile: Profile, calls: int, latency_s: float, seed: int = 0) -> Trace:
    """``calls`` calls over :data:`CHAIN`, each backend priced by ``profile``, each attempt about ``latency_s`` long."""
    rng = random.Random(f"{seed}-{profile.name}-{latency_s}")
    planned = tuple(Call(f"q{i:05d}", _attempts(rng, profile, latency_s)) for i in range(calls))
    prices = {name: estimate_micros(Decimal(profile.price_usd)) for name in CHAIN}
    return Trace(f"{profile.name}-{int(latency_s * 1000)}ms", CHAIN, prices, planned)


def single(name: str, calls: int, price_usd: str, actual_usd: float, delay_s: float) -> Trace:
    """``calls`` calls to one backend that always answers: the $10-window shape."""
    attempt = Attempt("vendor-a", "ok", estimate_micros(Decimal(price_usd)), actual_usd, delay_s)
    planned = tuple(Call(f"{name}-{i:03d}", (attempt,)) for i in range(calls))
    return Trace(name, ("vendor-a",), {"vendor-a": attempt.estimate_micros}, planned)
