"""Where the PostgreSQL server comes from: skip only when nothing asked for one."""

from __future__ import annotations

import pytest

from tests.gateway.accounting import postgres


def _enter(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    for name in ("CI", "WEBROUTER_TEST_POSTGRES", postgres.URL_VARIABLE):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(postgres, "_docker_ready", lambda: False)
    with postgres.server():
        pass


def test_with_nothing_asked_for_the_tests_skip_and_name_the_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(postgres.Unavailable, match=postgres.URL_VARIABLE):
        _enter(monkeypatch, {})


@pytest.mark.parametrize("env", [{"CI": "true"}, {"WEBROUTER_TEST_POSTGRES": "docker"}])
def test_a_container_asked_for_without_docker_fails_instead_of_skipping(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    with pytest.raises(postgres.Required, match="Docker is not available"):
        _enter(monkeypatch, env)


def test_a_given_url_is_used_as_is(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CI", "WEBROUTER_TEST_POSTGRES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(postgres.URL_VARIABLE, "postgresql://example.invalid/db")
    with postgres.server() as url:
        assert url == "postgresql://example.invalid/db"
