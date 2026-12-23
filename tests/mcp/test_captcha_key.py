"""What an MCP client reads about the CAPTCHA solver's key: how to set it, and never its value."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import SecretStr

from tests.providers.captcha_extension_helpers import CAPSOLVER, no_solver_environment
from web_router import CaptchaSolver, constants_captcha
from web_router._environment import environment
from web_router.exceptions import ConfigurationError, ProviderError
from web_router.mcp.masking import mask_configured, masking_too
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


def test_a_callers_solver_errors_name_only_their_own_configuration() -> None:
    fields = {
        "label": "CapSolver",
        "env_var": CAPSOLVER.env_key,
        "option": "captcha_solver",
        "reason": "x",
        "problems": "y",
    }
    download = {
        **fields,
        "url": CAPSOLVER.release.url,
        "reason": constants_captcha.MSG_CAPTCHA_CACHE_WRITABLE.format(path="/cache"),
    }
    with environment(False):
        shown = [
            error_text(ConfigurationError(constants_captcha.MSG_CAPTCHA_DOWNLOAD_FAILED.format(**download))),
            error_text(ConfigurationError(constants_captcha.MSG_CAPTCHA_KEY_REJECTED.format(**fields))),
            error_text(ConfigurationError(constants_captcha.MSG_CAPTCHA_BAD_SETTING.format(**fields))),
            error_text(ProviderError("local", constants_captcha.MSG_CAPTCHA_NOT_LOADED.format(**fields))),
        ]
    for text in shown:
        assert not re.search(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b", text) and "provider_config" not in text, text
    assert "chmod go-w" in shown[0] and "No browser was opened" in shown[0]


@pytest.mark.parametrize("key", ["CAP-0123456789abcdef", "CAP-7x"], ids=["long", "short"])
@pytest.mark.parametrize(
    "setting",
    [
        lambda key: {"captcha_solver": {"api_key": key}},
        lambda key: {"captcha_solver": CaptchaSolver(api_key=key)},
        lambda key: {"endpoint": SecretStr(key)},
    ],
    ids=["mapping", "CaptchaSolver", "SecretStr under a plain name"],
)
def test_a_callers_own_secret_is_masked_however_it_was_given(
    setting: Callable[[str], dict[str, Any]], key: str
) -> None:
    with masking_too({"local": setting(key)}):
        assert key not in error_text(ConfigurationError(f"rejected {key}"))
        assert mask_configured({"text": f"clientKey {key}", "key": key}) == {"text": "clientKey ***", "key": "***"}
