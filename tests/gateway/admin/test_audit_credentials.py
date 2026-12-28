"""``set-credential`` is audited like an admin change: the credential, never a value or what was typed as its name."""

from __future__ import annotations

import io
import threading
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, event, select, text
from sqlalchemy.exc import OperationalError
from tests.gateway.admin.audit_rows import audit_rows
from tests.gateway.admin.conftest import Cli
from tests.gateway.secrets.helpers import SECRET, new_key

from web_router_gateway.config import GatewayConfig
from web_router_gateway.secrets import bootstrap, unlock
from web_router_gateway.storage.models import audit_event, master_key_check, vendor_credential


@pytest.fixture
def stored(cli: Cli, monkeypatch: pytest.MonkeyPatch) -> Cli:
    cli.use_stored_credential("exa-main")
    monkeypatch.setenv("WEB_ROUTER_GATEWAY_MASTER_KEY", new_key())
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{SECRET}\n"))
    return cli


def test_a_stored_credential_leaves_a_row_without_its_value(stored: Cli) -> None:
    assert stored("set-credential", "exa-main", "api_key")[0] == 0
    with stored.store() as store:
        (row,) = audit_rows(store.engine)
    assert (row["action"], row["target"], row["delta"]) == ("credential.write", "exa-main", {})
    assert SECRET not in str(row) and "api_key" not in str(row)


@pytest.mark.parametrize("target", ["postgres"], indirect=True)  # SQLite has one writer at a time
def test_a_credential_set_during_a_rotation_is_kept_under_the_new_key(
    stored: Cli, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, new = new_key(), new_key()
    monkeypatch.setenv("GW_TEST_NEW", new)
    monkeypatch.setenv("GW_TEST_OLD", old)
    stored.use_stored_credential("exa-main", master_key="env:GW_TEST_NEW", previous_master_key="env:GW_TEST_OLD")
    codes: list[int] = []
    writer = threading.Thread(target=lambda: codes.append(stored("set-credential", "exa-main", "api_key")[0]))
    waited: list[bool] = []

    def set_meanwhile(*args: Any) -> None:
        if args[2].startswith("UPDATE vendor_credential") and not waited:
            writer.start()
            writer.join(1)
            waited.append(writer.is_alive())

    with stored.store() as store:
        both = {"secrets": {"master_key": "env:GW_TEST_NEW", "previous_master_key": "env:GW_TEST_OLD"}}
        bootstrap(store.engine, _keyed("GW_TEST_OLD")).write("exa-main", {"api_key": "test-earlier"})
        vault = unlock(store.engine, GatewayConfig.model_validate(both))
        assert vault is not None
        event.listen(store.engine, "before_cursor_execute", set_meanwhile)
        vault.rotate()
        writer.join(10)

        assert (waited, codes) == ([True], [0])
        after = unlock(store.engine, _keyed("GW_TEST_NEW"))
        assert after is not None and after.read("exa-main") == {"api_key": SECRET}
        assert [row["action"] for row in audit_rows(store.engine)] == ["credential.write"]


def test_a_rotation_and_its_row_are_saved_together_or_not_at_all(stored: Cli, monkeypatch: pytest.MonkeyPatch) -> None:
    assert stored("set-credential", "exa-main", "api_key")[0] == 0
    monkeypatch.setenv("GW_TEST_NEW", new_key())
    old = "env:WEB_ROUTER_GATEWAY_MASTER_KEY"
    stored.use_stored_credential("exa-main", master_key="env:GW_TEST_NEW", previous_master_key=old)
    assert stored("rotate-master-key")[0] == 0
    assert stored("rotate-master-key")[0] == 0  # changes nothing, so it leaves no row
    with stored.store() as store:
        _, row = audit_rows(store.engine)
        assert (row["actor_kind"], row["action"], row["target"], row["delta"]) == ("cli", "master_key.rotate", None, {})
        with store.engine.begin() as connection:
            connection.execute(text("DROP TABLE audit_event"))

    monkeypatch.setenv("GW_TEST_NEWEST", new_key())
    stored.use_stored_credential("exa-main", master_key="env:GW_TEST_NEWEST", previous_master_key="env:GW_TEST_NEW")
    code, _, err = stored("rotate-master-key")
    assert code != 0 and "saving the change and its audit row" in err
    with stored.store() as store:
        kept = unlock(store.engine, _keyed("GW_TEST_NEW"))
        assert kept is not None and kept.read("exa-main") == {"api_key": SECRET}


def _keyed(variable: str) -> GatewayConfig:
    return GatewayConfig.model_validate({"secrets": {"master_key": f"env:{variable}"}})


def test_a_credential_whose_row_cannot_be_written_leaves_neither_it_nor_its_master_key(stored: Cli) -> None:
    with stored.store() as store, store.engine.begin() as connection:
        connection.execute(text("DROP TABLE audit_event"))
    code, out, err = stored("set-credential", "exa-main", "api_key")
    assert code != 0 and "saving the change and its audit row" in err
    assert SECRET not in out + err
    with stored.store() as store, store.engine.connect() as connection:
        assert connection.execute(select(vendor_credential.c.id)).first() is None
        assert connection.execute(select(master_key_check.c.id)).first() is None


@pytest.mark.parametrize("command", [("set-credential", "exa-main", "api_key"), ("admin", "teams", "create", "growth")])
def test_a_commit_that_fails_is_reported_by_kind_alone(stored: Cli, command: tuple[str, ...]) -> None:
    def fail(connection: Connection) -> None:
        if connection.execute(select(audit_event.c.id)).first():
            raise OperationalError("COMMIT", {}, Exception("the driver's own text"))

    event.listen(Engine, "commit", fail)
    try:
        code, _, err = stored(*command)
    finally:
        event.remove(Engine, "commit", fail)
    assert code != 0 and "(OperationalError)" in err and "driver" not in err
