"""``set-credential`` is audited like an admin change: the credential, never a value or what was typed as its name."""

from __future__ import annotations

import io

import pytest
from sqlalchemy import Connection, Engine, event, select, text
from sqlalchemy.exc import OperationalError
from tests.gateway.admin.audit_rows import audit_rows
from tests.gateway.admin.conftest import Cli
from tests.gateway.secrets.helpers import SECRET, new_key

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
