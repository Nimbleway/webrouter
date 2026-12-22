"""``set-credential`` takes values from a hidden prompt or stdin; ``check-credentials`` proves they open."""

from __future__ import annotations

import getpass
import io
import logging
import warnings
from pathlib import Path

import pytest

from tests.gateway.secrets.helpers import SECRET, new_key
from web_router_gateway.cli import main
from web_router_gateway.config import load_config
from web_router_gateway.secrets import unlock
from web_router_gateway.storage import open_store

CONFIG = """
credentials:
  - {{ id: exa-main, vendor: exa, stored: true }}
  - {{ id: tavily-main, vendor: tavily, values: {{ api_key: env:TAVILY_API_KEY }} }}
data_dir: {data_dir}
"""


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "gateway.yaml"
    path.write_text(CONFIG.format(data_dir=tmp_path / "data"))
    monkeypatch.delenv("WEB_ROUTER_GATEWAY_MASTER_KEY", raising=False)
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
    key_file = path.parent / "data" / "master.key"
    assert f"master key at file:{key_file.resolve()}" in shown.out
    assert "opens all 1 stored credentials" in shown.out
    everything = shown.out + shown.err + caplog.text
    assert SECRET not in everything and key_file.read_text().strip() not in everything
    assert _stored(path) == {"api_key": SECRET, "app_key": f"{SECRET}-2"}


def test_a_terminal_is_prompted_without_echo(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prompts: list[str] = []
    monkeypatch.setattr("sys.stdin", _Terminal())
    monkeypatch.setattr(getpass, "getpass", lambda prompt: prompts.append(prompt) or SECRET)

    assert _run(path, "set-credential", "exa-main", "api_key") == 0
    assert prompts == ["api_key: "]
    assert _stored(path) == {"api_key": SECRET}


def test_a_terminal_that_would_echo_is_refused(
    path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def echoing(_prompt: str) -> str:
        warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning, stacklevel=2)
        return SECRET

    monkeypatch.setattr("sys.stdin", _Terminal())
    monkeypatch.setattr(getpass, "getpass", echoing)

    assert _run(path, "set-credential", "exa-main", "api_key") == 2
    assert "cannot hide what is typed" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("stdin", "args", "expected"),
    [
        ("x\n", ("exa-bulk", "api_key"), "no credential with that id"),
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
    assert not (path.parent / "data" / "master.key").exists()


def test_check_names_a_credential_with_no_secret(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(path, "check-credentials") == 1
    assert "credential exa-main: no secret is stored" in capsys.readouterr().err


def test_check_refuses_another_key_from_the_variable(
    path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _set(path, monkeypatch, SECRET) == 0
    monkeypatch.setenv("WEB_ROUTER_GATEWAY_MASTER_KEY", key := new_key())

    assert _run(path, "check-credentials") == 2
    err = capsys.readouterr().err
    assert "not the one this database was encrypted with" in err and key not in err


def test_an_unmigrated_database_is_reported(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (path.parent / "data" / "gateway.sqlite3").unlink()

    assert _run(path, "check-credentials") == 2
    assert "no Gateway schema" in capsys.readouterr().err
