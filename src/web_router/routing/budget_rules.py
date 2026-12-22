"""The rules of a :class:`~web_router.Budget` that are not amounts: what an unknown price counts as, and what a call
inside shared budgets keeps of its own.

:attr:`~web_router.Budget.unpriced` is read alike by the ledger, the candidate builder and the fit rule a router's
option and a mapped effort are held to, so an unpriced attempt is judged one way wherever it is priced.
"""

from __future__ import annotations

from dataclasses import replace

from web_router.constants_budget import UNPRICED_DENIED, UNPRICED_DENY, UNPRICED_UNMETERED
from web_router.constants_routing import MSG_BUDGET_UNPRICED
from web_router.exceptions_typed import InvalidParameterError
from web_router.routing.contract import Budget


def charged(cost: float | None, budget: Budget) -> float | None:
    """``cost``, or for an unknown one the flat estimate ``budget.unpriced`` sets; else it stays unknown."""
    return float(budget.unpriced) if cost is None and isinstance(budget.unpriced, int | float) else cost


def refused(cost: float | None, budget: Budget) -> str | None:
    """``UNPRICED_DENIED`` when ``cost`` is unknown and ``budget`` denies unpriced attempts; else ``None``."""
    return UNPRICED_DENIED if cost is None and budget.unpriced == UNPRICED_DENY else None


def within(own: Budget, pools: list[Budget]) -> Budget:
    """``own`` held to the shared budgets around it: strict if any is, and an ``unpriced`` none of them loosens.

    A deny in any wins; a flat estimate, the highest, holds only when every capped budget, the call's own included,
    sets one, as unknown prices otherwise never fit their caps; with no flat estimate, the call keeps its own.

    Raises:
        InvalidParameterError: when ``own`` is ``"unmetered"`` and a shared budget has a cost cap, as beside its own.
    """
    if own.unpriced == UNPRICED_UNMETERED and any(pool.max_cost_usd is not None for pool in pools):
        raise InvalidParameterError("unpriced", MSG_BUDGET_UNPRICED)
    strict = own.strict or any(pool.strict for pool in pools)
    policies = [own.unpriced, *(pool.unpriced for pool in pools)]
    flats = [one for one in policies if isinstance(one, int | float)]
    if UNPRICED_DENY in policies:
        return replace(own, strict=strict, unpriced=UNPRICED_DENY)
    if not flats or own.unpriced == UNPRICED_UNMETERED:  # an unmetered call stays so where nothing is capped
        return replace(own, strict=strict)
    capped = [one.unpriced for one in (own, *pools) if one.max_cost_usd is not None]
    flat = max(flats) if all(isinstance(one, int | float) for one in capped) else None
    return replace(own, strict=strict, unpriced=flat)
