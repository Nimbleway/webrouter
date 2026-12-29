"""The benchmark skips PostgreSQL when none was asked for, and fails when one was asked for and cannot run."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from tests.gateway import postgres
from tests.gateway.accounting import bench


def _server_raising(error: Exception) -> object:
    @contextmanager
    def server() -> Iterator[str]:
        raise error
        yield ""  # pragma: no cover

    return server


def test_no_server_asked_for_is_a_skip(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(bench, "_sqlite", lambda: None)
    monkeypatch.setattr(postgres, "server", _server_raising(postgres.Unavailable("set the variable")))
    bench.main()
    assert "postgres   skipped: set the variable" in capsys.readouterr().out


def test_a_requested_server_that_cannot_run_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bench, "_sqlite", lambda: None)
    monkeypatch.setattr(postgres, "server", _server_raising(postgres.Required("Docker is not available")))
    with pytest.raises(SystemExit) as exited:
        bench.main()
    assert exited.value.code == "postgres   cannot run: Docker is not available"
