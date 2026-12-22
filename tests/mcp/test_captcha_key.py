"""What an MCP client reads about the CAPTCHA solver's key: how to set it, and never its value."""

from __future__ import annotations

import pytest

from tests.providers.captcha_extension_helpers import CAPSOLVER, no_solver_environment
from web_router.exceptions import ConfigurationError
from web_router.mcp.masking import mask_configured
from web_router.mcp.messages import error_text
from web_router.providers._captcha_extension import resolve_solver

__all__ = ["no_solver_environment"]

pytestmark = pytest.mark.usefixtures("no_solver_environment")


def test_a_missing_key_names_the_variable_and_no_code() -> None:
    with pytest.raises(ConfigurationError) as raised:
        resolve_solver()
    text = error_text(raised.value)
    assert CAPSOLVER.env_key in text
    assert "provider_config" not in text and "}" not in text
    assert "load_env" not in text, "load_env does not load this key"


def test_the_key_is_masked_in_errors_and_results(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(CAPSOLVER.env_key, "CAP-0123456789abcdef")
    assert "0123456789abcdef" not in error_text(ConfigurationError("rejected CAP-0123456789abcdef"))
    assert mask_configured({"text": "clientKey CAP-0123456789abcdef"}) != {"text": "clientKey CAP-0123456789abcdef"}
