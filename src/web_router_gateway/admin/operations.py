"""The key operations the CLI and the admin REST API share; each returns the JSON view both show.

Inputs are checked before anything is written, so a refused call changes nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Engine

from web_router_gateway.admin import budgets, keys, views
from web_router_gateway.budgets.periods import Period


@dataclass(frozen=True)
class BudgetSpec:
    period: Period
    limit_micros: int
    hard: bool = True


def budget_spec(period: str, limit_usd: str | float, *, hard: bool = True) -> BudgetSpec:
    return BudgetSpec(budgets.check_period(period), budgets.limit_micros(limit_usd), hard)


def create(
    engine: Engine, name: str, *, owner: str | None = None, limits: Sequence[BudgetSpec] = (), timezone: str = "UTC"
) -> tuple[str, dict[str, Any]]:
    """Mint a named key with its budgets: the token, shown once, and the key's usage view."""
    new = keys.create_key(engine, name, owner=owner)
    try:
        for spec in limits:
            budgets.set_budget(engine, new.kid, spec.period, spec.limit_micros, hard=spec.hard)
    except Exception:
        keys.remove_new_key(engine, new.kid)  # never leave a key running without the budgets it was given
        raise
    return new.token, usage(engine, name, timezone=timezone)


def set_enabled(engine: Engine, name: str, enabled: bool) -> dict[str, Any]:
    return views.key_view(keys.set_enabled(engine, name, enabled))


def set_budget(
    engine: Engine, name: str, period: str, limit_usd: str | float | None, *, hard: bool = True, timezone: str = "UTC"
) -> dict[str, Any]:
    """Set (or, with no limit, remove) the key's budget for ``period``; returns its usage view."""
    checked = budgets.check_period(period)
    micros = None if limit_usd is None else budgets.limit_micros(limit_usd)
    key = keys.find_key(engine, name)
    budgets.set_budget(engine, key.kid, checked, micros, hard=hard, timezone=timezone)
    return usage(engine, name, timezone=timezone)


def usage(engine: Engine, name: str, *, timezone: str = "UTC") -> dict[str, Any]:
    key = keys.find_key(engine, name)
    return views.usage_view(key, budgets.read_usage(engine, key.kid, timezone=timezone))
