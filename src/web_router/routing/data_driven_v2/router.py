"""``DataDrivenRouterV2``: the tool from the request text, then provider and tier from the provider table, within
the budget left.

- Tool: :class:`~.tool_choice.ToolChoice`. An extract or browse with no URL in the prompt runs search or research.
  A research or browse whose cheapest row costs more than half the budget left runs search instead (extract, for a
  browse with a URL), so one call never takes most of the budget.
- Provider and tier: among the tool's rows whose cost fits the budget left (``budget.max_cost_usd``), the best
  measured quality; a tie goes to the cheaper row. When none of the tool's rows fits, search is tried; when nothing
  fits, the router has no opinion and the library's budget filter runs nothing over the budget.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any

from web_router.routing.contract import RouteDecision, RouteRequest, ToolName
from web_router.routing.data_driven_v2.tool_choice import DATA, ToolChoice

URL_RE = re.compile(r"https?://\S+")
ROUTER_NAME = "data-driven-v2"
BIG_CALL_SHARE = 0.5
"""A research or browse call may cost at most this share of the budget left, else a cheaper tool runs."""

# How a provider-table row runs in web-router: a search tier is a priced vendor mode, an Exa "agent" row is Exa
# search in a deeper mode, a Browser Use tier is the agent's model, and any other tier is the method's ``effort``.
SEARCH_MODE = {
    "exa.search@low": "exa-lite+fast",
    "exa.search@high": "exa-deep-lite+fast",
    "exa.agent@low": None,
    "exa.agent@high": "exa-deep",
    "parallel.search@low": "parallel-turbo+fast",
    "parallel.search@high": "parallel-advanced+fast",
    "keenable.search@low": "keenable-realtime+fast",
    "keenable.search@high": "keenable-pro+fast",
    "perplexity.search@low": "perplexity-fast",
    "perplexity.search@high": None,
    "linkup.search@low": "linkup-flash",
    "linkup.search@high": "linkup-standard",
    "you.search@base": "fast",
    "nimble.search@base": "fast",
    "tavily.search@base": "fast",
}
BROWSE_MODE = {
    "browser-use.browse@low": "browser-use-gemini-flash-lite-latest",
    "browser-use.browse@medium": None,
    "browser-use.browse@high": "browser-use-claude-sonnet-5",
}


@dataclass(frozen=True)
class Pick:
    chosen: str
    """The tool choice's own answer."""
    tool: str
    """The tool that runs, after the no-URL and budget rules."""
    row: str
    """``provider.method@tier``, as the provider table names its rows."""
    cost: float
    """The row's measured cost per call."""


def best_row(rows: list[dict[str, Any]], budget: float) -> dict[str, Any] | None:
    """The best-quality row whose cost fits ``budget``, a tie to the cheaper; ``None`` when none fits."""
    under = [r for r in rows if r["cost"] <= budget]
    if not under:
        return None
    return max(under, key=lambda r: (r["quality"], -r["cost"], -r["latency"]))


class DataDrivenRouterV2:
    """Asked by ``plan()`` and ``run()``; ``pick()`` gives the bare decision for an offline check."""

    route_tools: tuple[ToolName, ...] = ()
    route_modes = False
    router_name = ROUTER_NAME

    def __init__(self) -> None:
        self.tool_choice = ToolChoice.load()
        table = json.loads((DATA / "provider_table.json").read_text())
        self.version: str = table["version"]
        self.rows: dict[str, list[dict[str, Any]]] = table["rows"]
        # Browse has no list price (per-step billing): its measured cost per run, used only where the price list
        # has none, so Browse can run under a budget.
        from web_router.routing.pricing import register_measured_costs

        register_measured_costs(
            {
                ("browse", "browser-use", BROWSE_MODE[r["arm"]]): r["cost"]
                for r in self.rows["browse"]
                if r["arm"] in BROWSE_MODE
            }
        )

    def pick(self, prompt: str, budget_left: float | None) -> Pick | None:
        chosen = self.tool_choice.predict(prompt)
        tool = chosen
        has_url = bool(URL_RE.search(prompt))
        if tool in ("extract", "browse") and not has_url:
            tool = "search" if tool == "extract" else "research"
        left = math.inf if budget_left is None else budget_left
        if tool in ("research", "browse") and min(r["cost"] for r in self.rows[tool]) > left * BIG_CALL_SHARE:
            tool = "extract" if tool == "browse" and has_url else "search"
        row = best_row(self.rows[tool], left)
        if row is None and tool != "search":
            tool, row = "search", best_row(self.rows["search"], left)
        return None if row is None else Pick(chosen, tool, row["arm"], row["cost"])

    @property
    def extra_modes(self) -> dict[str, list[str]]:
        """The vendor modes a provider-table row can name, per backend: web-router offers them priced."""
        asked: dict[str, list[str]] = {}
        for row, mode in SEARCH_MODE.items():
            if mode:
                asked.setdefault(row.split(".")[0], []).append(mode)
        asked["browser-use"] = [m for m in BROWSE_MODE.values() if m]
        return asked

    def route(self, req: RouteRequest) -> RouteDecision:
        left = req.budget.max_cost_usd if req.budget is not None else None
        p = self.pick(req.prompt, left)
        if p is None:
            return RouteDecision(reason=f"{ROUTER_NAME} {self.version}: nothing fits the budget left ({left})")
        provider, rest = p.row.split(".", 1)
        method, tier = rest.split("@")
        tool: ToolName = p.tool  # type: ignore[assignment]
        reason = f"{ROUTER_NAME} {self.version}: tool_choice={p.chosen} tool={p.tool} row={p.row} budget_left={left}"
        if method in ("search", "agent") and p.row in SEARCH_MODE:
            mode = SEARCH_MODE[p.row]
            return RouteDecision(
                tools=["search"], attempts=[f"search:{provider}" + (f":{mode}" if mode else "")], reason=reason
            )
        if method == "browse":
            mode = BROWSE_MODE[p.row]
            return RouteDecision(
                tools=["browse"], attempts=["browse:browser-use" + (f":{mode}" if mode else "")], reason=reason
            )
        params = {tool: {"effort": tier}} if tier != "base" else None
        return RouteDecision(tools=[tool], providers={tool: [provider]}, params=params, reason=reason)
