"""The key is checked before anything is served, and a restored database opens only with its own key."""

from __future__ import annotations

import base64
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import Table, delete, insert, select, text, update

from tests.gateway.secrets.helpers import KEY_VARIABLE, SECRET, configured, new_key, with_key
from tests.gateway.storage.conftest import Target
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.secrets import SecretsError, bootstrap, unlock, vault
from web_router_gateway.secrets.envelope import seal_check
from web_router_gateway.storage import open_store
from web_router_gateway.storage.models import master_key_check, vendor_credential
from web_router_gateway.storage.store import Store


def _open(target: Target) -> Store:
    return open_store(target.config, migrate_schema=True, environ=target.environ)


def _seed(target: Target) -> None:
    with _open(target) as store:
        bootstrap(store.engine, target.config, target.environ).write("exa-main", {"api_key": SECRET})


def _restored(target: Target, host: Path) -> Target:
    """The database on a fresh host, which holds nothing else of the old one."""
    if target.dialect == "postgres":
        return replace(target, config=configured(target, data_dir=str(host)))
    host.mkdir()
    assert target.config.data_dir is not None
    shutil.copy(Path(target.config.data_dir) / "gateway.sqlite3", host)
    return replace(target, config=configured(target, data_dir=str(host)))


def test_a_fresh_host_with_the_backed_up_key_reads_the_credential(target: Target, tmp_path: Path) -> None:
    old = with_key(target, new_key())
    _seed(old)
    fresh = _restored(old, tmp_path / "fresh")

    with _open(fresh) as store:
        opened = unlock(store.engine, fresh.config, fresh.environ)
        assert opened is not None and opened.read("exa-main") == {"api_key": SECRET}


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        (new_key(), "not the one this database was encrypted with"),
        ("", f"{KEY_VARIABLE} is not set"),
        (f"{new_key()}!", "32 random bytes in base64"),
        (base64.b64encode(b"hunter2-short").decode(), "32 random bytes in base64"),
    ],
    ids=["wrong", "absent", "not base64", "too short"],
)
def test_a_fresh_host_without_that_key_is_refused(target: Target, tmp_path: Path, key: str, expected: str) -> None:
    old = with_key(target, new_key())
    _seed(old)
    fresh = with_key(_restored(old, tmp_path / "fresh"), key)

    with _open(fresh) as store:
        for start in (unlock, bootstrap):
            with pytest.raises(SecretsError, match=expected) as raised:
                start(store.engine, fresh.config, fresh.environ)
            assert not key or key not in str(raised.value)
            assert raised.value.__cause__ is None


@pytest.mark.parametrize(
    ("emptied", "expected"),
    [(vendor_credential, "never replaces that key"), (master_key_check, "no master key check")],
    ids=["only the check left", "only a credential left"],
)
def test_no_key_is_created_for_a_database_already_in_use(
    target: Target, tmp_path: Path, emptied: Table, expected: str
) -> None:
    keyed = with_key(target, new_key())
    _seed(keyed)
    unset = replace(target, config=configured(target, data_dir=str(tmp_path / "data")))

    with _open(unset) as store:
        with store.engine.begin() as connection:
            connection.execute(delete(emptied))
        with pytest.raises(SecretsError, match=expected):
            bootstrap(store.engine, unset.config, unset.environ)
    assert not (tmp_path / "data" / "master.key").exists()


def test_the_first_credential_creates_a_private_key_file_on_sqlite_only(
    target: Target, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    unset = replace(target, config=configured(target, data_dir=str(tmp_path / "data")))
    key_file = tmp_path / "data" / "master.key"

    with _open(unset) as store:
        assert unlock(store.engine, unset.config, unset.environ) is None
        if target.dialect == "postgres":
            with pytest.raises(SecretsError, match=r"set secrets\.master_key"):
                bootstrap(store.engine, unset.config, unset.environ)
            assert not key_file.exists()
            return
        bootstrap(store.engine, unset.config, unset.environ)
        assert key_file.stat().st_mode & 0o777 == 0o600
        notice = capsys.readouterr().err
        assert notice.count("\n") == 1 and f"created the master key file {key_file}" in notice
        assert unlock(store.engine, unset.config, unset.environ) is not None


@pytest.mark.parametrize("target", ["sqlite"], indirect=True)
def test_a_key_file_another_run_created_is_used_as_it_is_unless_others_can_read_it(
    target: Target, tmp_path: Path
) -> None:
    (tmp_path / "data").mkdir()
    key_file, key = tmp_path / "data" / "master.key", new_key()
    key_file.write_text(key)
    key_file.chmod(0o640)

    with _open(target) as store:
        with pytest.raises(GatewayConfigError, match="other users can read"):
            bootstrap(store.engine, target.config)
        key_file.chmod(0o600)
        bootstrap(store.engine, target.config)
        assert key_file.read_text() == key


@pytest.mark.parametrize("target", ["sqlite"], indirect=True)
def test_a_key_file_that_cannot_be_created_says_why(target: Target, tmp_path: Path) -> None:
    (tmp_path / "taken").write_text("")
    config = configured(target, data_dir=str(tmp_path / "taken" / "data"))

    with _open(target) as store, pytest.raises(GatewayConfigError, match="cannot create the master key file"):
        bootstrap(store.engine, config)


def test_a_process_that_loses_the_first_use_race_must_hold_the_same_key(
    target: Target, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = with_key(target, new_key())
    read = vault.master_key.read

    with _open(mine) as store:

        def adopted_meanwhile(*args: object) -> bytes:
            monkeypatch.setattr(vault.master_key, "read", read)
            with store.engine.begin() as connection:
                connection.execute(insert(master_key_check).values(id=1, sealed=seal_check(b"0" * 32)))
            return read(mine.config, mine.environ)

        monkeypatch.setattr(vault.master_key, "read", adopted_meanwhile)
        with pytest.raises(SecretsError, match="not the one"):
            bootstrap(store.engine, mine.config, mine.environ)


def test_a_write_replaces_every_value_and_the_database_holds_only_ciphertext(target: Target) -> None:
    keyed = with_key(target, new_key())
    _seed(keyed)

    with _open(keyed) as store:
        opened = bootstrap(store.engine, keyed.config, keyed.environ)
        opened.write("exa-main", {"token": f"{SECRET}-2"})
        assert opened.read("exa-main") == {"token": f"{SECRET}-2"}
        with store.engine.connect() as connection:
            rows = [*connection.execute(select(vendor_credential)), *connection.execute(select(master_key_check))]
        dump = b"".join(column for row in rows for column in row if isinstance(column, bytes))
        key = keyed.environ[KEY_VARIABLE]
        assert not [secret for secret in (SECRET.encode(), key.encode(), base64.b64decode(key)) if secret in dump]
        assert key not in repr(opened) and repr(base64.b64decode(key)) not in repr(opened)


def test_an_absent_moved_or_unreachable_credential_is_refused(target: Target) -> None:
    keyed = with_key(target, new_key())
    _seed(keyed)

    with _open(keyed) as store:
        opened = bootstrap(store.engine, keyed.config, keyed.environ)
        with pytest.raises(SecretsError, match="no secret is stored"):
            opened.read("exa-bulk")
        with store.engine.begin() as connection:
            connection.execute(update(vendor_credential).values(id="exa-bulk"))
        with pytest.raises(SecretsError, match="does not decrypt"):
            opened.read("exa-bulk")
        with store.engine.begin() as connection:
            connection.execute(text("DROP TABLE vendor_credential"))
        with pytest.raises(SecretsError, match=r"refused the encrypted credentials \(\w+\)$") as raised:
            opened.read("exa-bulk")
        assert raised.value.__cause__ is None
