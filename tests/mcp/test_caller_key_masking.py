"""The keys a caller's router was given in code are masked out of a failure's text, wherever the config holds them."""

from __future__ import annotations

from typing import Any

import pytest

from web_router.mcp.masking import mask_configured_text, masking_too

KEY = "caller-fake-key-0001"
"""A synthetic credential, with no vendor's prefix."""

SHAPES: dict[str, dict[str, Any]] = {
    "flat": {"exa": {"api_key": KEY}},
    "members_config": {"auto": {"members_config": {"exa": {"api_key": KEY}}}},
    "chain_pair": {"auto": {"chain": [("exa", {"api_key": KEY})]}},
    "chain_by_method": {"auto": {"chain": {"search": [("exa", {"token": KEY})]}}},
    "list_under_a_key": {"custom": {"api_keys": [KEY, "caller-fake-key-0002"]}},
    "nested_block_under_a_key": {"custom": {"credentials": {"primary": KEY}}},
}


@pytest.mark.parametrize("config", SHAPES.values(), ids=SHAPES.keys())
def test_a_key_echoed_in_a_backend_error_is_masked_whatever_shape_held_it(config: dict[str, Any]) -> None:
    with masking_too(config):
        assert KEY not in mask_configured_text(f"401 invalid key {KEY}")
    assert KEY in mask_configured_text(f"401 invalid key {KEY}")  # only for the call that held it


def test_a_setting_beside_the_key_and_a_blank_key_are_left_alone() -> None:
    with masking_too({"auto": {"members_config": {"datadog": {"api_key": " ", "site": "us5"}}}}):
        assert mask_configured_text("site us5") == "site us5"
