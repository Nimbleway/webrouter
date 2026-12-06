"""Shared key and setting resolution."""

from __future__ import annotations

import pickle

import pytest

from web_router.constants import MSG_NO_API_KEY
from web_router.constants_managed import MANAGED_SOLUTION_URL, MSG_MANAGED_SOLUTION
from web_router.exceptions import ConfigurationError
from web_router.providers._utils import credential_given, resolve_api_key, resolve_setting

ENV_VAR = "ACME_TEST_VALUE"


@pytest.mark.parametrize("value", ["", " ", "\n"])
def test_a_blank_key_variable_is_missing(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    """A whitespace-only key would otherwise reach httpx as an illegal header and fail every call."""
    monkeypatch.setenv(ENV_VAR, value)
    with pytest.raises(ConfigurationError):
        resolve_api_key(None, env_var=ENV_VAR, provider="acme")


@pytest.mark.parametrize("value", ["", " ", "\n"])
def test_a_blank_setting_variable_is_missing(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv(ENV_VAR, value)
    with pytest.raises(ConfigurationError):
        resolve_setting(None, env_var=ENV_VAR, provider="acme", setting="zone")


def test_a_padded_value_comes_back_stripped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_VAR, "  abc\n")
    assert resolve_api_key(None, env_var=ENV_VAR, provider="acme") == "abc"
    assert resolve_setting(None, env_var=ENV_VAR, provider="acme", setting="zone") == "abc"


@pytest.mark.parametrize("explicit", ["", " "])
def test_a_blank_explicit_value_falls_back_to_the_variable(monkeypatch: pytest.MonkeyPatch, explicit: str) -> None:
    monkeypatch.setenv(ENV_VAR, "abc")
    assert resolve_api_key(explicit, env_var=ENV_VAR, provider="acme") == "abc"
    assert resolve_setting(explicit, env_var=ENV_VAR, provider="acme", setting="zone") == "abc"


@pytest.mark.parametrize(
    ("explicit", "env", "given"),
    [(None, None, False), (" ", "\n", False), ("abc", None, True), (None, " abc ", True), ("", "abc", True)],
)
def test_credential_given_follows_the_same_rule_and_never_raises(
    monkeypatch: pytest.MonkeyPatch, explicit: str | None, env: str | None, given: bool
) -> None:
    if env is None:
        monkeypatch.delenv(ENV_VAR, raising=False)
    else:
        monkeypatch.setenv(ENV_VAR, env)
    assert credential_given(explicit, ENV_VAR) is given
    if given:
        assert resolve_api_key(explicit, env_var=ENV_VAR, provider="acme")
    else:
        with pytest.raises(ConfigurationError):
            resolve_api_key(explicit, env_var=ENV_VAR, provider="acme")


@pytest.mark.parametrize("bad", ["example.com OR site:evil.com", "a.com -x", 'a.com"', "site:a.com", "localhost", ""])
def test_site_operators_refuse_a_value_that_is_not_a_domain(bad: str) -> None:
    from web_router.providers._search_text import site_operators

    with pytest.raises(ValueError, match="not a domain"):
        site_operators([bad])
    with pytest.raises(ValueError, match="not a domain"):
        site_operators(None, [bad])


def test_site_operators_keep_a_domain_and_a_path() -> None:
    from web_router.providers._search_text import site_operators

    assert site_operators(["docs.python.org/3/library", "en.wikipedia.org"], ["x.co"]) == [
        "site:docs.python.org/3/library OR site:en.wikipedia.org",
        "-site:x.co",
    ]


def test_a_missing_vendor_key_ends_with_the_managed_option(monkeypatch: pytest.MonkeyPatch) -> None:
    """The one place the library points at the managed option: a web vendor's key is missing."""
    monkeypatch.delenv(ENV_VAR, raising=False)
    with pytest.raises(ConfigurationError) as raised:
        resolve_api_key(None, env_var=ENV_VAR, provider="acme")
    message = str(raised.value)
    assert message.startswith(MSG_NO_API_KEY.format(provider="acme", env_var=ENV_VAR))
    assert message.endswith(MSG_MANAGED_SOLUTION)
    assert "https://docs.nimbleway.com/nimble-sdk/web-router/overview" in message


def test_the_managed_option_is_added_once_through_pickling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_VAR, raising=False)
    with pytest.raises(ConfigurationError) as raised:
        resolve_api_key(None, env_var=ENV_VAR, provider="acme")
    assert str(pickle.loads(pickle.dumps(raised.value))).count(MANAGED_SOLUTION_URL) == 1


def test_a_missing_key_that_is_not_a_vendors_has_no_managed_option() -> None:
    """An LLM judge's or decider's key is not something the managed option holds."""
    assert MANAGED_SOLUTION_URL not in str(ConfigurationError.missing_api_key("openai-judge", "OPENAI_API_KEY"))
