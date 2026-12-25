"""Audit rows older than a year go, in batches, on the recovery pass."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, insert, text
from tests.gateway.admin.audit_rows import audit_rows

from web_router_gateway.audit import retention
from web_router_gateway.audit.retention import drop_old
from web_router_gateway.server import recovery
from web_router_gateway.storage.models import audit_event


def _add(engine: Engine, *days_old: int) -> None:
    now = datetime.now(UTC)
    row = {"actor_kind": "cli", "action": "team.create", "outcome": "done"}
    rows = [{**row, "at": now - timedelta(days=days), "team": str(days)} for days in days_old]
    with engine.begin() as connection:
        connection.execute(insert(audit_event), rows)


def test_rows_older_than_a_year_go_in_batches(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(retention, "DELETE_BATCH", 2)
    _add(engine, 364, 366, 367, 368)
    assert [drop_old(engine), drop_old(engine), drop_old(engine)] == [2, 1, 0]
    assert [row["team"] for row in audit_rows(engine)] == ["364"]


def test_the_recovery_pass_drops_old_rows(engine: Engine) -> None:
    _add(engine, 1, 366)
    assert recovery._recover(engine) == 0
    assert [row["team"] for row in audit_rows(engine)] == ["1"]


def test_a_clean_up_that_fails_does_not_fail_the_recovery_pass(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE audit_event"))
    assert recovery._recover(engine) == 0
    assert "could not drop old audit rows" in caplog.text
