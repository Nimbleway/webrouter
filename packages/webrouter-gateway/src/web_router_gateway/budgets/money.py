"""Money is integer micro-dollars: estimates round up, settlements round to the nearest micro-dollar."""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

MICROS_PER_DOLLAR = Decimal(1_000_000)


def estimate_micros(dollars: Decimal) -> int:
    """A hold never falls short of a known price, so an estimate rounds up."""
    return int((dollars * MICROS_PER_DOLLAR).to_integral_value(rounding=ROUND_CEILING))


def settled_micros(dollars: Decimal) -> int:
    """A reported cost rounds to the nearest micro-dollar."""
    return int((dollars * MICROS_PER_DOLLAR).to_integral_value(rounding=ROUND_HALF_UP))


def charge(micros: int) -> int:
    """Refuse a negative charge before it touches the ledger."""
    if micros < 0:
        raise ValueError(f"a charge cannot be negative: {micros}")
    return micros
