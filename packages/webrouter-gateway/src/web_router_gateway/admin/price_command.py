"""``webrouter-gateway admin prices``: the price routes' operations, from the host, with the same JSON on stdout."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine

from web_router_gateway.admin import prices
from web_router_gateway.audit.recorder import CLI, perform

HELP = {
    "METHOD": "the method: " + ", ".join(prices.BACKENDS),
    "BACKEND": "the backend's name, such as exa",
    "USD": "US dollars for one search, URL, answer or live data run",
}


def configure(actions: Any, leaf: Callable[..., argparse.ArgumentParser]) -> None:
    """Add the ``prices`` command group under ``admin``; ``leaf(verbs, name, help, action)`` adds one command."""
    group = actions.add_parser("prices", help="Set your own price for a backend's method.", allow_abbrev=False)
    verbs = group.add_subparsers(dest="prices_command", metavar="ACTION", required=True)

    def command(name: str, help_text: str, work: Callable[..., Any], *values: str, audited: str | None = None) -> None:
        def action(engine: Engine, args: argparse.Namespace, _timezone: str) -> int:
            given = [getattr(args, value) for value in values]
            shown = work(engine, *given) if audited is None else perform(engine, CLI, audited, work, *given)
            print(json.dumps(shown, indent=2))
            return 0

        parser = leaf(verbs, name, help_text, action)
        for value in values:
            parser.add_argument(value, metavar=value, help=HELP[value])

    command("list", "List the overrides in force and their version.", prices.list_prices)
    set_help = "Charge a price of your own from the next call."
    command("set", set_help, prices.set_price, "METHOD", "BACKEND", "USD", audited="price.set")
    clear_help = "Go back to the list price from the next call."
    command("clear", clear_help, prices.clear_price, "METHOD", "BACKEND", audited="price.clear")
