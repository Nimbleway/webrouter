"""One browser session's money: its minutes are held before they begin, and those used are charged at its end.

They are held in blocks, each a hold of its own: the first as ``<request id>``, the next as ``<request id>:1`` and so
on. So a crash costs the blocks held, not the longest session, and a block counts against the budget period it is
taken in.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from web_router.routing.price_snapshot import snapshot_in_force
from web_router_gateway.auth import Principal
from web_router_gateway.browser.constants import BLOCK_MINUTES, PRICED_METHOD, SECONDS_PER_MINUTE
from web_router_gateway.budgets import estimate_micros, release, renew, settle
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.config.schema_browser import WORKERS
from web_router_gateway.constants_providers import BROWSER_METHOD
from web_router_gateway.execution.constants import ANSWERED, FAILED, HOLD_SECONDS, MIN_HOLD_MICROS, MS_PER_SECOND
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.grants import Grant
from web_router_gateway.execution.hold import reserve_hold
from web_router_gateway.storage.events import AttemptRecord, CallRecord, record, sink_for

log = logging.getLogger(__name__)


@dataclass
class Meter:
    """The holds of the session ``request_id`` on ``vendor``. Reserving, renewing and settling block on the store."""

    engine: Engine
    config: GatewayConfig
    principal: Principal
    request_id: str
    vendor: str
    minute_usd: Decimal
    fee_usd: Decimal
    """Added once to the price of the minutes: the flat price of solving CAPTCHAs, or 0."""
    held: int = 0
    """How many minutes are held so far."""
    _blocks: list[int] = field(default_factory=list)
    """What each hold taken is for, in micros."""

    @property
    def longest(self) -> int:
        """The most minutes the session may live."""
        return self.config.browser.max_minutes

    def micros(self, minutes: int) -> int:
        return estimate_micros(self.minute_usd * minutes + self.fee_usd)

    def begun(self, seconds: float) -> int:
        """What the minutes begun in ``seconds`` cost, up to the minutes held."""
        return self.micros(min(max(math.ceil(seconds / SECONDS_PER_MINUTE), 1), self.held))

    def reserve(self, grant: Grant) -> None:
        """Hold the next block of minutes, or refuse it as any paid call is refused. The key's cap is on their sum."""
        block = BLOCK_MINUTES if self.vendor == WORKERS else self.longest
        minutes = min(self.held + block, self.longest)
        price = self.micros(minutes)
        if grant.max_cost_micros is not None and price > grant.max_cost_micros:
            raise ExecutionError(ExecutionCode.COST_CAP_EXCEEDED)
        micros, hold = max(price - sum(self._blocks), MIN_HOLD_MICROS), self._hold_id(len(self._blocks))
        try:
            reserve_hold(self.engine, self.config, self.principal, hold, micros, datetime.now(UTC))
        except ExecutionError as error:
            # Only this session uses the id of a later block, so an earlier try took it and its answer was lost.
            if not self._blocks or error.code is not ExecutionCode.DUPLICATE_REQUEST_ID:
                raise
        self._blocks.append(micros)
        self.held = minutes

    def renew(self) -> bool:
        """Push the expiry of every hold out; ``False`` when one is no longer held."""
        expires_at = int(datetime.now(UTC).timestamp()) + HOLD_SECONDS
        with self.engine.connect() as connection:
            return all([renew(connection, self._hold_id(n), expires_at) for n in range(len(self._blocks))])

    def settle(self, seconds: float, *, opened: bool, refused: bool, released: bool) -> None:
        """Charge the minutes begun in ``seconds`` and the fee; all that is held unless the release was confirmed.

        An open that was ``refused``, by the vendor or before it was asked, costs nothing, as a refused paid call does.
        A block not reached is given back. A store that fails here leaves the holds to orphan recovery, which charges
        all of them.
        """
        charged = 0 if refused else self.begun(seconds) if released else sum(self._blocks)
        try:
            with self.engine.connect() as connection:
                for n, held in enumerate(self._blocks):
                    due, sink = min(charged, held), sink_for(self._record(seconds, opened, n))
                    charged -= due
                    if due or not n:
                        settle(connection, self._hold_id(n), due, sink=sink)
                    else:
                        release(connection, self._hold_id(n), sink=sink)
                # A block whose hold was taken but whose answer was lost, if there is one.
                release(connection, self._hold_id(len(self._blocks)), sink=record)
        except SQLAlchemyError:
            log.warning("could not settle a browser session; orphan recovery charges what it held", exc_info=True)

    def _hold_id(self, block: int) -> str:
        return f"{self.request_id}:{block}" if block else self.request_id

    def _record(self, seconds: float, opened: bool, block: int) -> CallRecord:
        """The spend event of ``block``'s hold. Only the first has the time and the attempt, so they count once."""
        outcome, held = ANSWERED if opened else FAILED, self._blocks[block]
        lasted = int(seconds * MS_PER_SECOND)
        first = CallRecord(
            request_id=self.request_id,
            key_id=self.principal.kid,
            team_id=self.principal.team,
            method=BROWSER_METHOD,
            selected_backend=self.vendor if opened else None,
            answered_position=0 if opened else None,
            outcome=outcome,
            estimated_micros=held,
            total_ms=lasted,
            attempts=(AttemptRecord(self.vendor, outcome, latency_ms=lasted, estimated_micros=held),),
        )
        return replace(first, attempts=(), answered_position=None, total_ms=None) if block else first


def minute_price(vendor: str) -> Decimal:
    """One minute of a session on ``vendor``, as the price snapshot in force lists it.

    ``unpriced`` gives no way round a missing price: what an open session may cost must be held in full.
    """
    listed = snapshot_in_force().listed(PRICED_METHOD, vendor, None)
    if listed is None:
        raise ExecutionError(ExecutionCode.UNPRICED_DENIED)
    return Decimal(str(listed))
