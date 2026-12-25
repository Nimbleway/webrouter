"""``webrouter-gateway admin audit``: read the audit log from the host, as JSON."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine

from web_router_gateway.audit.log import FILTERS, read_log


def configure(actions: Any, leaf: Callable[..., argparse.ArgumentParser]) -> None:
    """Add the command under ``admin``; ``leaf(actions, name, help, action)`` adds one command."""
    parser = leaf(actions, "audit", "Show the newest admin changes and refused attempts, as JSON.", _read)
    for name, help_text in FILTERS.items():
        parser.add_argument(f"--{name}", help=help_text)


def _read(engine: Engine, args: argparse.Namespace, _timezone: str) -> int:
    given = {name: value for name in FILTERS if (value := getattr(args, name)) is not None}
    print(json.dumps(read_log(engine, given), indent=2))
    return 0
