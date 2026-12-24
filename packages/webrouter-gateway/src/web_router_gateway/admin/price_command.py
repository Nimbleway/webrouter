"""``webrouter-gateway admin prices``: the price routes' operations, from the host, with the same JSON on stdout."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine

from web_router_gateway.admin import prices

HELP = {
    "METHOD": "the method: " + ", ".join(prices.BACKENDS),
    "BACKEND": "the backend's name, such as exa",
    "USD": "US dollars for one search, URL, answer or live data run",
}


def configure(actions: Any, leaf: Callable[..., argparse.ArgumentParser]) -> None:
    """Add the ``prices`` command group under ``admin``; ``leaf(verbs, name, help, action)`` adds one command."""
    group = actions.add_parser("prices", help="Set your own price for a backend's method.", allow_abbrev=False)
    verbs = group.add_subparsers(dest="prices_command", metavar="ACTION", required=True)

    def command(name: str, help_text: str, work: Callable[..., Any], *values: str) -> None:
        def action(engine: Engine, args: argparse.Namespace, _timezone: str) -> int:
            shown = prices.in_transaction(engine, work, *(getattr(args, value) for value in values))
            print(json.dumps(shown, indent=2))
            return 0

        parser = leaf(verbs, name, help_text, action)
        for value in values:
            parser.add_argument(value, metavar=value, help=HELP[value])

    command("list", "List the overrides in force and their version.", prices.list_prices)
    command("set", "Charge a price of your own from the next call.", prices.set_price, "METHOD", "BACKEND", "USD")
    command("clear", "Go back to the list price from the next call.", prices.clear_price, "METHOD", "BACKEND")
