"""A refused routing profile's error: it names the option at fault, never a value it holds, a pasted key perhaps."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from tests.gateway.providers.test_profiles import PASTED, _config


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
