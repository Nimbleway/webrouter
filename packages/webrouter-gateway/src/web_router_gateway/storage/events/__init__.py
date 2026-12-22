"""The Gateway's event store: spend, ordered attempts, accessed domains and the export outbox.

Each is written by a budget spend sink inside the transaction that moves the money, so a committed
bill always has its events, and a rolled-back one has none. Pass :func:`sink_for` (with the call's
:class:`CallRecord`) to ``settle`` and ``release``, and :data:`record` to ``recover_orphans`` and
``post_verified``. Exporters read the outbox with :func:`pending`.
"""

from __future__ import annotations

from web_router_gateway.storage.events.outbox import OutboxEntry, pending
from web_router_gateway.storage.events.records import AttemptRecord, CallRecord
from web_router_gateway.storage.events.writer import record, sink_for

__all__ = ["AttemptRecord", "CallRecord", "OutboxEntry", "pending", "record", "sink_for"]
