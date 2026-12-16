"""Context configuration failures through the public router, before network I/O."""

from __future__ import annotations

import pytest

from tests.test_context_http import KEY, _assert_safe
from tests.test_context_http import context_http as context_http
from web_router import WebRouter
from web_router.exceptions import ConfigurationError, ProviderError


def test_keyless_is_explicit_and_keeps_auto_capabilities_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    from web_router import configured_providers
    from web_router.constants import AUTO_KEYLESS
    from web_router.registry_methods import keyless_by_method

    monkeypatch.delenv("CONTEXT_DEV_API_KEY", raising=False)
    with pytest.raises(ConfigurationError), WebRouter(provider="context") as router:
        router.search("keyless")
    assert "context" not in configured_providers()
    assert "context" not in dict(AUTO_KEYLESS)
    assert "context" not in keyless_by_method()["search"]


def test_keyless_redirects_are_refused_with_custom_headers(context_http: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CONTEXT_DEV_API_KEY", raising=False)
    with (
        WebRouter(
            provider="context",
            provider_config={
                "context": {
                    "allow_keyless": True,
                    "base_url": context_http,
                    "headers": {"X-API-Key": KEY},
                    "follow_redirects": True,
                }
            },
        ) as router,
        pytest.raises(ConfigurationError),
    ):
        router.search("keyless")


def test_invalid_header_values_do_not_expose_credentials(context_http: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CONTEXT_DEV_API_KEY", raising=False)
    with (
        WebRouter(
            provider="context",
            provider_config={
                "context": {
                    "allow_keyless": True,
                    "base_url": context_http,
                    "headers": {"Authorization": KEY + "\u2603"},
                }
            },
        ) as router,
        pytest.raises((ConfigurationError, ProviderError)) as caught,
    ):
        router.search("keyless")
    _assert_safe(caught.value)
