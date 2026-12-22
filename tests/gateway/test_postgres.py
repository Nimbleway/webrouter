"""How the Gateway tests find PostgreSQL: a named server, a container CI requires, or a skip."""

from __future__ import annotations

import subprocess

import pytest

from tests.gateway import postgres


@pytest.fixture
def no_server(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in (postgres.URL_VARIABLE, "WEBROUTER_TEST_POSTGRES", "CI"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_a_named_server_wins_over_ci_and_needs_no_docker(no_server: pytest.MonkeyPatch) -> None:
    no_server.setenv("CI", "true")
    no_server.setenv(postgres.URL_VARIABLE, "postgresql://localhost:5432/postgres")
    no_server.setattr(postgres.shutil, "which", lambda _name: None)
    with postgres.server() as url:
        assert url == "postgresql://localhost:5432/postgres"


def test_a_docker_daemon_that_does_not_answer_fails_the_run(no_server: pytest.MonkeyPatch) -> None:
    no_server.setenv("CI", "true")
    no_server.setattr(postgres.shutil, "which", lambda _name: "/usr/bin/docker")
    no_server.setattr(postgres.subprocess, "run", lambda *_a, **_k: subprocess.CompletedProcess([], 1))
    with pytest.raises(postgres.Required, match="Docker is not available"), postgres.server():
        pass


def test_without_a_server_or_ci_the_tests_skip_naming_the_variable(no_server: pytest.MonkeyPatch) -> None:
    with pytest.raises(postgres.Unavailable, match=postgres.URL_VARIABLE), postgres.server():
        pass


@pytest.mark.parametrize(("variable", "value"), [("CI", "true"), ("WEBROUTER_TEST_POSTGRES", "docker")])
def test_a_required_container_without_docker_fails_the_run(
    no_server: pytest.MonkeyPatch, variable: str, value: str
) -> None:
    no_server.setenv(variable, value)
    no_server.setattr(postgres.shutil, "which", lambda _name: None)
    with pytest.raises(postgres.Required, match="Docker is not available"), postgres.server():
        pass


def test_the_session_fixture_fails_rather_than_skips_when_required(no_server: pytest.MonkeyPatch) -> None:
    no_server.setenv("CI", "true")
    no_server.setattr(postgres.shutil, "which", lambda _name: None)
    outcome: BaseException | None = None
    try:
        next(postgres.session_server())
    except BaseException as raised:  # a skip is an exception too, and must not pass for a failure
        outcome = raised
    assert isinstance(outcome, pytest.fail.Exception), outcome
    assert "cannot run" in str(outcome)


def test_the_session_fixture_skips_locally_naming_the_variable(no_server: pytest.MonkeyPatch) -> None:
    with pytest.raises(pytest.skip.Exception, match=postgres.URL_VARIABLE):
        next(postgres.session_server())


def test_the_probe_retries_until_the_server_accepts(no_server: pytest.MonkeyPatch) -> None:
    no_server.setattr(postgres.time, "sleep", lambda _seconds: None)
    refusals = [ConnectionRefusedError(), ConnectionRefusedError()]

    def probe() -> None:
        if refusals:
            raise refusals.pop()

    postgres.retry_connect(probe, deadline=float("inf"))
    assert refusals == []


def test_the_probe_gives_up_past_its_deadline(no_server: pytest.MonkeyPatch) -> None:
    def probe() -> None:
        raise ConnectionRefusedError

    with pytest.raises(ConnectionRefusedError):
        postgres.retry_connect(probe, deadline=0.0)
