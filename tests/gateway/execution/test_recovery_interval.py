"""Recovery keeps running after a pass that charged nothing, so a hold that expires later is still charged."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, select, update
from tests.gateway.execution.conftest import WIDE, Rig, config, new_id

from web_router_gateway.execution.hold import reserve_hold
from web_router_gateway.server import recovery
from web_router_gateway.storage.models import budget_reservations as holds


async def test_a_hold_that_expires_after_the_first_pass_is_charged_by_a_later_one(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    passes: list[int] = []
    count = recovery._recover

    def counted(engine: Engine) -> int:
        passes.append(count(engine))
        return passes[-1]

    monkeypatch.setattr(recovery, "RECOVERY_INTERVAL_SECONDS", 0.05)
    monkeypatch.setattr(recovery, "_recover", counted)
    await asyncio.to_thread(reserve_hold, rig.engine, config(), WIDE, new_id(), 1000, datetime.now(UTC))
    recovering = asyncio.create_task(recovery.recover_every_interval(rig.engine))
    try:
        async with asyncio.timeout(5):
            while not passes:
                await asyncio.sleep(0.01)
            assert passes[0] == 0 and _hold(rig) == ("held", False)  # a live hold is left alone
            with rig.engine.begin() as connection:
                connection.execute(update(holds).values(expires_at=int(time.time()) - 3600))
            while _hold(rig)[0] == "held":
                await asyncio.sleep(0.01)
    finally:
        recovering.cancel()
    assert _hold(rig) == ("settled", True)


def _hold(rig: Rig) -> tuple[str, bool]:
    with rig.engine.connect() as connection:
        state, assumed = connection.execute(select(holds.c.state, holds.c.assumed)).one()
    return str(state), bool(assumed)
