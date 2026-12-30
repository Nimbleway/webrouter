"""``set-credential`` takes values from a hidden prompt or stdin; ``check-credentials`` proves they open."""

from __future__ import annotations

import getpass
import io
import logging
import os
import warnings
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import select, update

from tests.gateway.secrets.helpers import SECRET, new_key
from web_router_gateway.cli import main
from web_router_gateway.config import load_config
from web_router_gateway.secrets import bootstrap, unlock
from web_router_gateway.storage import open_store
from web_router_gateway.storage.models import vendor_credential

CONFIG = """
credentials:
  - {{ id: exa-main, vendor: exa, stored: true }}
  - {{ id: tavily-main, vendor: tavily, values: {{ api_key: env:TAVILY_API_KEY }} }}
data_dir: {data_dir}
"""


KEY_VARIABLE = "WEB_ROUTER_GATEWAY_MASTER_KEY"


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "gateway.yaml"
    path.write_text(CONFIG.format(data_dir=tmp_path / "data"))
    monkeypatch.setenv(KEY_VARIABLE, new_key())
    assert main(["--config", str(path), "migrate"]) == 0
    return path


def _run(path: Path, *args: str) -> int:
    return main(["--config", str(path), *args])


def _set(path: Path, monkeypatch: pytest.MonkeyPatch, stdin: str, *args: str) -> int:
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    return _run(path, "set-credential", *(args or ("exa-main", "api_key")))


def _stored(path: Path) -> dict[str, str]:
    config = load_config(path).config
    with open_store(config) as store:
        vault = unlock(store.engine, config)
        assert vault is not None
        return vault.read("exa-main")


def test_values_from_stdin_are_stored_and_never_shown(
    path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)

    assert _set(path, monkeypatch, f"{SECRET}\n{SECRET}-2\n", "exa-main", "api_key", "app_key") == 0
    assert _run(path, "check-credentials") == 0
    assert _run(path, "export-config") == 0

    shown = capsys.readouterr()
    assert "open all 1 stored credentials" in shown.out
    everything = shown.out + shown.err + caplog.text
    assert SECRET not in everything and os.environ[KEY_VARIABLE] not in everything
    assert _stored(path) == {"api_key": SECRET, "app_key": f"{SECRET}-2"}


@pytest.mark.parametrize("database", ["data/gateway.sqlite3", "elsewhere/gateway.sqlite3"])
def test_without_a_master_key_the_first_secret_is_refused_and_no_key_is_written(
    path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], database: str
) -> None:
    (path.parent / "elsewhere").mkdir()
    monkeypatch.setenv("WEB_ROUTER_GATEWAY_DATABASE_URL", f"sqlite:///{path.parent / database}")
    monkeypatch.delenv(KEY_VARIABLE)
    assert _run(path, "migrate") == 0
    before = set(path.parent.rglob("*"))

    assert _set(path, monkeypatch, f"{SECRET}\n") == 2

    err = capsys.readouterr().err
    assert "set secrets.master_key" in err and "openssl rand -base64 32" in err
    assert set(path.parent.rglob("*")) == before


@pytest.mark.parametrize("encoding", ["utf-8", "latin-1"])  # the locale's own
@pytest.mark.parametrize("mark", [b"\xef\xbb\xbf", b""], ids=["byte order mark", "plain"])
def test_a_piped_value_is_read_as_utf8_without_its_byte_order_mark(
    path: Path, monkeypatch: pytest.MonkeyPatch, mark: bytes, encoding: str
) -> None:
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(mark + b"sk-\xc3\xa9\r\n"), encoding=encoding))

    assert _run(path, "set-credential", "exa-main", "api_key") == 0
    assert _stored(path) == {"api_key": "sk-\u00e9"}


def test_a_terminal_is_prompted_without_echo(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prompts: list[str] = []
    monkeypatch.setattr("sys.stdin", _Terminal())
    monkeypatch.setattr(getpass, "getpass", lambda prompt: prompts.append(prompt) or SECRET)

    assert _run(path, "set-credential", "exa-main", "api_key") == 0
    assert prompts == ["api_key: "]
    assert _stored(path) == {"api_key": SECRET}


def _echoing(_prompt: str) -> str:
    warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning, stacklevel=2)
    return SECRET


def _closed(_prompt: str) -> str:
    raise EOFError


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        (_echoing, "cannot hide what is typed"),
        (_closed, "closed before a value was typed"),
        (lambda _prompt: "Zq9\udce9Xw7", "not UTF-8"),
    ],
)
def test_a_prompt_that_would_echo_is_closed_or_gives_a_bad_byte_is_refused(
    path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    prompt: Callable[[str], str],
    expected: str,
) -> None:
    monkeypatch.setattr("sys.stdin", _Terminal())
    monkeypatch.setattr(getpass, "getpass", prompt)

    assert _run(path, "set-credential", "exa-main", "api_key") == 2
    assert expected in capsys.readouterr().err


@pytest.mark.parametrize(
    ("stdin", "args", "expected"),
    [
        ("x\n", ("tavily-main", "api_key"), "no credential with that id"),
        ("x\n", ("exa-main", f"api_key={SECRET}"), "never the value itself"),
        ("x\nx\n", ("exa-main", "api_key", "api_key"), "each value's name once"),
        (f"{SECRET}\nextra\n", ("exa-main", "api_key"), "exactly one line per name"),
        ("\n", ("exa-main", "api_key"), "the value of api_key is empty"),
        (f" {SECRET}\n", ("exa-main", "api_key"), "the value of api_key starts or ends with whitespace"),
    ],
)
def test_bad_input_is_refused_without_repeating_it(
    path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    stdin: str,
    args: tuple[str, ...],
    expected: str,
) -> None:
    assert _set(path, monkeypatch, stdin, *args) == 2
    err = capsys.readouterr().err
    assert expected in err and SECRET not in err


@pytest.mark.parametrize(  # how Python would read stdin depends on the locale
    ("encoding", "errors"), [("utf-8", "strict"), ("utf-8", "surrogateescape"), ("latin-1", "strict")]
)
def test_a_byte_that_is_not_utf8_is_refused_without_repeating_it(
    path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], encoding: str, errors: str
) -> None:
    piped = io.TextIOWrapper(io.BytesIO(b"good\nZq9\xe9Xw7\n"), encoding=encoding, errors=errors)
    monkeypatch.setattr("sys.stdin", piped)

    assert _run(path, "set-credential", "exa-main", "api_key", "app_key") == 2
    err = capsys.readouterr().err.lower()
    assert "not utf-8" in err and not [part for part in ("zq9", "xw7", "xe9", "dce9") if part in err]
    assert _run(path, "check-credentials") == 1
    assert "no secret is stored" in capsys.readouterr().err


def test_check_reports_a_stored_value_that_is_not_utf8(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = load_config(path).config
    with open_store(config) as store:
        bootstrap(store.engine, config).write("exa-main", {"api_key": "Zq9\udce9Xw7"})

    assert _run(path, "check-credentials") == 1
    err = capsys.readouterr().err
    assert "credential exa-main: a stored value holds a byte that is not UTF-8" in err and "Zq9" not in err


def test_check_names_a_credential_with_no_secret(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(path, "check-credentials") == 1
    assert "credential exa-main: no secret is stored" in capsys.readouterr().err


def test_check_says_when_there_was_nothing_to_check(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path.write_text(path.read_text().replace("stored: true", "values: { api_key: env:EXA_API_KEY }"))

    assert _run(path, "check-credentials") == 0
    assert "nothing was checked" in capsys.readouterr().out


def test_check_fails_when_a_stored_secret_does_not_open(
    path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _set(path, monkeypatch, f"{SECRET}\n") == 0
    with open_store(load_config(path).config) as store, store.engine.begin() as connection:
        ciphertext = connection.execute(select(vendor_credential.c.ciphertext)).scalar_one()
        connection.execute(update(vendor_credential).values(ciphertext=ciphertext[:-1] + bytes([ciphertext[-1] ^ 1])))

    assert _run(path, "check-credentials") == 1
    assert "credential exa-main: the stored credential does not decrypt" in capsys.readouterr().err


def test_an_unmigrated_database_is_reported(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (path.parent / "data" / "gateway.sqlite3").unlink()

    assert _run(path, "check-credentials") == 2
    assert "no Gateway schema" in capsys.readouterr().err
