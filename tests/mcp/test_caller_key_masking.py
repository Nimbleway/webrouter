"""The keys a caller's router was given in code are masked out of a failure's text, wherever the config holds them."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from web_router.mcp.masking import CREDENTIAL_SETTINGS, mask_configured_text, masking_too
from web_router.mcp.redaction import secret_field

KEY = "caller-fake-key-0001"
"""A synthetic credential, with no vendor's prefix."""

SHAPES: dict[str, dict[str, Any]] = {
    "chain_pair": {"auto": {"chain": [("exa", {"api_key": KEY})]}},
    "list_under_a_key": {"custom": {"api_keys": [KEY, "caller-fake-key-0002"]}},
    "nested_block_under_a_key": {"custom": {"credentials": {"primary": KEY}}},
    "credential_setting": {"oxylabs": {"username": KEY, "api_key": "caller-fake-key-0002"}},
}


@pytest.mark.parametrize("config", SHAPES.values(), ids=SHAPES.keys())
def test_a_key_echoed_in_a_backend_error_is_masked_whatever_shape_held_it(config: dict[str, Any]) -> None:
    with masking_too(config):
        assert KEY not in mask_configured_text(f"401 invalid key {KEY}")
    assert KEY in mask_configured_text(f"401 invalid key {KEY}")  # only for the call that held it


def test_a_setting_beside_the_key_and_a_blank_key_are_left_alone() -> None:
    with masking_too({"auto": {"members_config": {"datadog": {"api_key": " ", "site": "us5"}}}}):
        assert mask_configured_text("site us5") == "site us5"


def test_every_provider_setting_read_from_a_credential_variable_is_masked() -> None:
    providers = Path(__file__).parents[2] / "src" / "web_router" / "providers"
    settings = {name for path in providers.rglob("*.py") for name in re.findall(r'setting="(\w+)"', path.read_text())}
    assert settings and {name for name in settings if not secret_field(name)} <= CREDENTIAL_SETTINGS
