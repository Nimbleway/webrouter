"""Settle one hold with its events in a process of its own, then die by SIGKILL.

``python -m tests.gateway.events.crash_child <dialect> <url> <reservation> <when>``: ``when`` is
``before_commit`` (killed inside the settling transaction, its rows written and not committed) or
``after_commit`` (killed right after the settlement returns). No cleanup runs either way.
"""

from __future__ import annotations

import os
import signal
import sys

from sqlalchemy import Connection

from tests.gateway.accounting.db import sqlite_engine
from tests.gateway.events.helpers import CALL
from tests.gateway.postgres import engine as postgres_engine
from web_router_gateway import budgets
from web_router_gateway.budgets import SpendEvent
from web_router_gateway.storage.events import sink_for

SETTLED_MICROS = 9_000


def _die() -> None:
    os.kill(os.getpid(), signal.SIGKILL)


def main(dialect: str, url: str, reservation_id: str, when: str) -> None:
    engine = sqlite_engine(url) if dialect == "sqlite" else postgres_engine(url)

    def sink(connection: Connection, event: SpendEvent) -> None:
        sink_for(CALL)(connection, event)
        if when == "before_commit":
            _die()

    with engine.connect() as connection:
        budgets.settle(connection, reservation_id, SETTLED_MICROS, sink=sink)
        _die()


if __name__ == "__main__":
    main(*sys.argv[1:5])
