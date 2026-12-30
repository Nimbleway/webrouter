"""One browser session's money: the most it can cost is held before it opens, and its minutes are charged at its end."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from web_router.routing.price_snapshot import snapshot_in_force
from web_router_gateway.auth import Principal
from web_router_gateway.browser.constants import PRICED_METHOD, SECONDS_PER_MINUTE, SESSION_MINUTES
from web_router_gateway.budgets import estimate_micros, renew, settle
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.config.schema_browser import WORKERS, Captcha, Workers
from web_router_gateway.constants_providers import BROWSER_METHOD
from web_router_gateway.execution.constants import ANSWERED, FAILED, HOLD_SECONDS, MS_PER_SECOND
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.grants import Grant
from web_router_gateway.execution.hold import reserve_hold
from web_router_gateway.storage.events import AttemptRecord, CallRecord, sink_for

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Meter:
    """The hold ``request_id`` of one session on ``vendor``. Every method blocks on the store."""

    engine: Engine
    config: GatewayConfig
    principal: Principal
    request_id: str
    vendor: str
    minute_usd: Decimal
    fee_usd: Decimal
    """Added once to the price of the minutes: the flat price of solving CAPTCHAs, or 0."""

    def micros(self, minutes: int) -> int:
        return estimate_micros(self.minute_usd * minutes + self.fee_usd)

    def reserve(self, grant: Grant) -> None:
        """Hold the price of the longest session, or refuse the open as any paid call is refused."""
        held = self.micros(SESSION_MINUTES)
        if grant.max_cost_micros is not None and held > grant.max_cost_micros:
            raise ExecutionError(ExecutionCode.COST_CAP_EXCEEDED)
        reserve_hold(self.engine, self.config, self.principal, self.request_id, held, datetime.now(UTC))

    def renew(self) -> bool:
        """Push the hold's expiry out; ``False`` when it is no longer held."""
        expires_at = int(datetime.now(UTC).timestamp()) + HOLD_SECONDS
        with self.engine.connect() as connection:
            return renew(connection, self.request_id, expires_at)

    def settle(self, seconds: float, *, opened: bool, refused: bool, released: bool) -> bool:
        """Charge the minutes begun in ``seconds`` and the fee; all of the hold unless the vendor confirmed the release.

        Returns whether the charge is known to be recorded.

        An open that was ``refused``, by the vendor or before it was asked, costs nothing, as a refused paid call does.

        A store that fails here leaves the hold to orphan recovery, which charges all of it, even of a refused open.
        """
        begun = min(max(math.ceil(seconds / SECONDS_PER_MINUTE), 1), SESSION_MINUTES)
        charged = 0 if refused else self.micros(begun if released else SESSION_MINUTES)
        try:
            with self.engine.connect() as connection:
                return settle(connection, self.request_id, charged, sink=sink_for(self._record(seconds, opened)))
        except SQLAlchemyError:
            log.warning("could not settle a browser session; orphan recovery charges its full hold", exc_info=True)
            return False

    def _record(self, seconds: float, opened: bool) -> CallRecord:
        outcome, held = ANSWERED if opened else FAILED, self.micros(SESSION_MINUTES)
        lasted = int(seconds * MS_PER_SECOND)
        return CallRecord(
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


def minute_price(vendor: str, workers: Workers | None) -> Decimal:
    """One minute of a session: the operator's price on ``workers``, else the one in the price snapshot in force.

    ``unpriced`` gives no way round a missing price: what an open session may cost must be held in full.
    """
    if workers and vendor == WORKERS:
        return Decimal(str(workers.minute_usd))
    listed = snapshot_in_force().listed(PRICED_METHOD, vendor, None)
    if listed is None:
        raise ExecutionError(ExecutionCode.UNPRICED_DENIED)
    return Decimal(str(listed))


def captcha_fee(captcha: Captcha | None) -> Decimal:
    """What a session that solves CAPTCHAs costs on top of its minutes, or 0 for one that does not."""
    return Decimal(str(captcha.session_usd)) if captcha else Decimal(0)
