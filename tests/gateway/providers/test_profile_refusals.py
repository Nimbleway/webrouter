"""A refused routing profile's error: it names the option at fault, never a value it holds, a pasted key perhaps."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import ValidationError

from tests.gateway.providers.test_profiles import PASTED, SECRET, URL, _config
from web_router.routing.registry import register_router, unregister_router


@pytest.mark.parametrize("scores", [{"exa": PASTED}, {PASTED: 0.5}, {"exa": 123456789}, None])
def test_a_refused_profile_never_echoes_what_its_options_hold(scores: dict[str, Any] | None) -> None:
    options = {"prefer": PASTED} if scores is None else {"prefer": "accurate", "accuracy": {"search": scores}}
    with pytest.raises(ValidationError) as refused:  # the library's reason quotes the value: it may be a pasted key
        _config({"router": "preferred", "options": options})

    message = refused.value.errors()[0]["msg"]
    assert "cannot be built" in message and PASTED not in message and "123456789" not in message


@pytest.mark.parametrize("pasted", ["pasted\\into", "pasted'into", 'pasted"into', "pasted'in\"to"])
@pytest.mark.parametrize("where", ["prefer", "score"])
def test_a_refused_profile_hides_a_value_its_reason_quotes_escaped(pasted: str, where: str) -> None:
    scores = {"search": {"exa": pasted}}  # the reason quotes it with repr(), which escapes the first and last
    options = {"prefer": pasted} if where == "prefer" else {"prefer": "accurate", "accuracy": scores}
    with pytest.raises(ValidationError) as refused:
        _config({"router": "preferred", "options": options})

    assert "pasted" not in refused.value.errors()[0]["msg"]


@pytest.mark.parametrize(
    ("profile", "named"),
    [
        ({"router": "remote", "options": {"url": "not-a-url"}}, "['url']"),
        ({"router": "remote", "options": {"url": URL, "timeout_s": -1}}, "['timeout_s']"),
        ({"router": "fallback", "options": {"routers": ["rules", {"name": "remote", "url": "x"}]}}, "['url']"),
    ],
)
def test_a_refused_profile_names_the_library_option_at_fault(profile: dict[str, Any], named: str) -> None:
    with pytest.raises(ValidationError) as refused:
        _config(profile | {"secret": SECRET})

    assert named in refused.value.errors()[0]["msg"]


@pytest.mark.parametrize("key", [PASTED, "Pasted_Key", "pasted1key", "pasted.key", "_pasted", "pasted__key"])
def test_a_refused_profile_hides_a_key_not_shaped_like_an_option(key: str) -> None:
    with pytest.raises(ValidationError) as refused:  # a key pasted where an option name belongs
        _config({"router": "remote", "options": {"url": URL, key: 1}, "secret": SECRET})

    message = refused.value.errors()[0]["msg"]
    assert "cannot be built" in message and key not in message


@pytest.mark.parametrize(
    "options",
    [
        {"Pasted_KEY123": "KEY123"},
        {"b": "KEY123", "Pasted_KEY123": 1},
        {"route_tools": "KEY123", "timeout_s": "Pasted_KEY123"},
        {"timeout_s": "Pasted_KEY123", "route_tools": "KEY123"},
    ],
)
def test_a_refused_profile_hides_what_holds_another_hidden_part(options: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as refused:
        _config({"router": "remote", "options": {"url": URL, **options}, "secret": SECRET})

    assert "Pasted" not in refused.value.errors()[0]["msg"]


@pytest.mark.parametrize(("key", "shown"), [("a" * 24, True), ("a" * 25, False), ("a" * 12 + "_" + "a" * 11, True)])
def test_a_key_shaped_like_an_option_is_shown_up_to_its_length(key: str, shown: bool) -> None:
    with pytest.raises(ValidationError) as refused:
        _config({"router": "remote", "options": {"url": URL, key: 1}, "secret": SECRET})

    assert (repr(key) in refused.value.errors()[0]["msg"]) is shown


@pytest.mark.parametrize(
    ("router", "shown"), [(PASTED, False), ("pasted-router-name", False), ("cheapest_first", True)]
)
def test_a_router_name_is_shown_only_when_it_is_built_in(router: str, shown: bool) -> None:
    with pytest.raises(ValidationError) as refused:  # an unknown name may be a pasted key; a built-in one is not
        _config({"router": router, "options": {"unknown_option": 1}})

    message = refused.value.errors()[0]["msg"]
    assert "cannot be built" in message and (router in message) is shown


@pytest.mark.parametrize(("value", "shown"), [("paste", True), ("pasted", False)])
def test_a_value_is_hidden_from_six_characters(value: str, shown: bool) -> None:
    with pytest.raises(ValidationError) as refused:  # a shorter one stays readable: the reason's own words are short
        _config({"router": "optimize_for", "options": {"optimize_for": value}})

    assert (repr(value) in refused.value.errors()[0]["msg"]) is shown


def _picky(**config: Any) -> None:
    name, value = next(iter(config.items()))  # quotes the value bare, as a plugin's own reason may
    raise (ValueError if name == "mode" else TypeError)(f"{name} {value} is not one of fast, deep")


@pytest.fixture
def picky() -> Iterator[None]:
    register_router("picky", _picky)
    yield
    unregister_router("picky")


@pytest.mark.usefixtures("picky")
@pytest.mark.parametrize("option", ["mode", "kind"])
def test_a_plugin_router_that_quotes_a_value_bare_is_hidden_too(option: str) -> None:
    with pytest.raises(ValidationError) as refused:
        _config({"router": "picky", "options": {option: PASTED, "decision_cost_usd": 0}}, external=True)

    message = refused.value.errors()[0]["msg"]
    assert "cannot be built" in message and PASTED not in message


@pytest.mark.usefixtures("picky")
@pytest.mark.parametrize(
    "keys", [["Pasted_KEY123"], ["t, d"], ["Pasted_KEY123_TAIL", "Pasted_KEY123"]], ids=["long", "short", "nested"]
)
def test_a_plugin_router_that_quotes_a_key_bare_hides_a_long_one_and_keeps_its_own_words(keys: list[str]) -> None:
    options: dict[str, Any] = dict.fromkeys(keys, 1) | {"decision_cost_usd": 0}
    with pytest.raises(ValidationError) as refused:  # the short one is also part of the reason's own words
        _config({"router": "picky", "options": options}, external=True)

    message = refused.value.errors()[0]["msg"]
    assert "Pasted" not in message and "TAIL" not in message and "is not one of fast, deep" in message
