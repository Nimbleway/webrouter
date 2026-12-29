"""Key writes store what was asked for, whatever the database does with time zones."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import Engine, update

from tests.gateway.auth.conftest import Target
from web_router_gateway.auth import Plane, create_virtual_key, rotate, set_off
from web_router_gateway.auth.keys import parse
from web_router_gateway.auth.records import load
from web_router_gateway.storage import GatewayStoreError, open_store
from web_router_gateway.storage.models import meta


def test_an_expiry_in_another_zone_is_stored_as_the_same_moment(engine: Engine) -> None:
    moment = datetime(2030, 1, 1, 12, 0, tzinfo=timezone(timedelta(hours=3)))
    new = create_virtual_key(engine, team="t", expires_at=moment)
    with engine.connect() as connection:
        record = load(connection, Plane.DATA, new.kid)
    assert record is not None and record.expires_at == datetime(2030, 1, 1, 9, 0, tzinfo=UTC)


def test_an_expiry_without_a_zone_is_refused(engine: Engine) -> None:
    with pytest.raises(ValueError, match="timezone"):
        create_virtual_key(engine, team="t", expires_at=datetime(2030, 1, 1))


def test_a_second_rotation_keeps_the_first_rotations_secret_as_previous(engine: Engine) -> None:
    new = create_virtual_key(engine, team="t")
    first = rotate(engine, Plane.DATA, new.kid, timedelta(minutes=5))
    second = rotate(engine, Plane.DATA, new.kid, timedelta(minutes=5))
    assert first is not None and second is not None
    with engine.connect() as connection:
        record = load(connection, Plane.DATA, new.kid)
    assert record is not None
    assert record.previous_hash == parse(first.token).secret_hash  # type: ignore[union-attr]
    assert record.secret_hash == parse(second.token).secret_hash  # type: ignore[union-attr]


def test_revoking_a_member_credential_is_final(engine: Engine) -> None:
    with pytest.raises(ValueError, match="a revoked key cannot be switched back on"):
        set_off(engine, Plane.MEMBER, "a" * 12, off=False)


def test_hashes_stay_out_of_a_records_repr(engine: Engine) -> None:
    new = create_virtual_key(engine, team="t")
    with engine.connect() as connection:
        record = load(connection, Plane.DATA, new.kid)
    assert new.secret_hash not in repr(record)


def test_a_store_from_before_the_key_tables_is_refused_at_open(target: Target) -> None:
    store = open_store(target.config, migrate_schema=True, environ=target.environ)
    with store, store.engine.begin() as connection:
        connection.execute(update(meta).values(schema_version=1))
    with pytest.raises(GatewayStoreError, match="run `webrouter-gateway migrate`"):
        open_store(target.config, environ=target.environ)
