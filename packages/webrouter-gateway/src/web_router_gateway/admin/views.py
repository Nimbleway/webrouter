"""How the admin shows keys and spend: one JSON shape for the REST API and ``--json``, and a text summary.

Money is given both as integer micro-dollars and as a dollar string, so scripts never parse text.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from web_router_gateway.admin.budgets import BudgetUsage
from web_router_gateway.admin.keys import KeyInfo
from web_router_gateway.budgets.money import MICROS_PER_DOLLAR

MSG_NO_BUDGET = "no budget set: spend is counted against a key's budgets, so set one to track it"
SHOWN_ONCE = "This is the only time the secret is shown: store it now. Only its hash is kept."


def usd(micros: int) -> str:
    """``$0.25``, ``$5.00``, ``$0.000125``: at least cents, never a rounded-away micro-dollar."""
    amount = Decimal(micros) / MICROS_PER_DOLLAR
    text = f"{amount:.6f}".rstrip("0")
    whole, _, cents = text.partition(".")
    return f"${whole}.{cents.ljust(2, '0')}"


def key_view(key: KeyInfo) -> dict[str, Any]:
    shown = {"kid": key.kid, "name": key.name, "team": key.team, "owner": key.owner, "enabled": key.enabled}
    held_by = {"service_account": key.service_account, "issued_by": key.issued_by}
    return {**shown, **held_by, "allowed_cidrs": list(key.allowed_cidrs)}


def budget_view(budget: BudgetUsage) -> dict[str, Any]:
    limit = budget.window_limit_micros if budget.window_limit_micros is not None else budget.limit_micros
    hard = budget.window_hard if budget.window_hard is not None else budget.hard
    left = max(0, limit - budget.spent_micros - budget.reserved_micros)
    return {
        "period": budget.period,
        "hard": budget.hard,
        "limit_micros": budget.limit_micros,
        "limit_usd": usd(budget.limit_micros),
        "period_start": budget.period_start,
        "window_open": budget.window_limit_micros is not None,
        "window_limit_micros": limit,
        "window_hard": hard,
        "spent_micros": budget.spent_micros,
        "spent_usd": usd(budget.spent_micros),
        "reserved_micros": budget.reserved_micros,
        "overage_micros": budget.overage_micros,
        "remaining_micros": left,
        "remaining_usd": usd(left),
    }


def usage_view(key: KeyInfo, budgets: list[BudgetUsage]) -> dict[str, Any]:
    return {**key_view(key), "budgets": [budget_view(b) for b in budgets]}


def usage_text(view: dict[str, Any]) -> str:
    state = "enabled" if view["enabled"] else "disabled"
    lines = [f"key {view['name']!r} (key id {view['kid']}, team {view['team']}): {state}"]
    if view["allowed_cidrs"]:
        lines.append("allowed from: " + ", ".join(view["allowed_cidrs"]))
    if not view["budgets"]:
        lines.append(MSG_NO_BUDGET)
    for budget in view["budgets"]:
        kind = "hard" if budget["window_hard"] else "soft"
        lines.append(
            f"{budget['period']} budget {usd(budget['window_limit_micros'])} ({kind}), period from "
            f"{budget['period_start']}: spent {budget['spent_usd']}, held {usd(budget['reserved_micros'])}, "
            f"over {usd(budget['overage_micros'])}, left {budget['remaining_usd']}"
        )
        if budget["window_limit_micros"] != budget["limit_micros"]:
            lines.append(f"  the limit becomes {budget['limit_usd']} from the next {budget['period']}")
    return "\n".join(lines)
