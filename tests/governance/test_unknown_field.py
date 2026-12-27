"""A policy error hides an unknown field's name, which the caller wrote and may hold a credential."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from web_router.governance import Policy


def test_an_unknown_field_is_hidden_and_a_known_one_still_named() -> None:
    with pytest.raises(ValidationError) as refused:
        Policy.model_validate({"domains": {"allow": [""], "https://u:pw9@h/": 1}})
    locs = sorted(error["loc"] for error in refused.value.errors())
    assert locs == [("domains", "<unknown field>"), ("domains", "allow", 0)]
    assert "pw9" not in str(refused.value)
