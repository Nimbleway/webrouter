"""Over MCP, a missing vendor key says how to add the key first and points at the managed option last."""

from __future__ import annotations

import pytest

from web_router.constants_managed import MANAGED_SOLUTION_URL, MSG_MANAGED_SOLUTION
from web_router.exceptions import ConfigurationError
from web_router.mcp.key_text import key_hint
from web_router.mcp.messages import error_text

KEY = "WR_TEST_MANAGED_KEY"


def test_a_missing_vendor_key_ends_with_the_managed_option_after_the_key_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(KEY, raising=False)
    text = error_text(ConfigurationError.missing_vendor_key("tavily", KEY))
    assert "provider_config" not in text
    assert text.endswith(MSG_MANAGED_SOLUTION)
    assert text.index(key_hint()) < text.index(MANAGED_SOLUTION_URL)
    assert text.count(MANAGED_SOLUTION_URL) == 1  # the redactor leaves a public docs link whole


def test_an_error_without_the_managed_option_gains_none() -> None:
    assert MANAGED_SOLUTION_URL not in error_text(ConfigurationError.missing_api_key("openai-judge", "OPENAI_API_KEY"))
