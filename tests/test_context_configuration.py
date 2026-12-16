"""Context configuration failures through the public router, before network I/O."""

from __future__ import annotations

import pytest

from tests.conftest import FakeProvider
from tests.test_context_http import KEY, _assert_safe
from tests.test_context_http import context_http as context_http
from tests.test_context_keyless_http import keyless_http as keyless_http
from web_router import WebRouter
from web_router.constants import AUTO_KEYLESS
from web_router.exceptions import ConfigurationError, ProviderError
from web_router.exceptions_typed import AllProvidersFailedError
from web_router.registry import register_provider, unregister_provider
from web_router.types import SearchRequest, SearchResponse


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


def test_default_auto_never_sends_anonymous_context_for_a_blank_key(keyless_http: str) -> None:
    class Unavailable(FakeProvider):
        def _respond(self, request: SearchRequest) -> SearchResponse:
            raise ProviderError(self.name, "Fixture fallback unavailable")

    for name, _ in AUTO_KEYLESS:
        register_provider(name, type("Unavailable", (Unavailable,), {"name": name}))
    try:
        with (
            WebRouter(
                provider="auto",
                use_environment=False,
                provider_config={
                    "context": {
                        "api_key": " ",
                        "allow_keyless": True,
                        "base_url": keyless_http,
                    }
                },
            ) as router,
            pytest.raises(AllProvidersFailedError),
        ):
            router.search("keyless")
    finally:
        for name, _ in AUTO_KEYLESS:
            unregister_provider(name)
