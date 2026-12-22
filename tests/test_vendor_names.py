"""The vendor names on calls, responses and errors: the same thing as the provider names. Offline."""

from __future__ import annotations

import asyncio
import inspect
from typing import Any

import pytest

import web_router
from web_router import AsyncWebRouter, ProviderError, SearchResponse, WebRouter
from web_router.types_vendor import vendor_names

METHODS = (
    "search",
    "extract",
    "answer",
    "live_data",
    "research",
    "submit_research",
    "browse",
    "submit_browse",
    "open_browser",
)


@pytest.mark.parametrize("router", [WebRouter, AsyncWebRouter])
@pytest.mark.parametrize("method", METHODS)
def test_every_method_takes_the_vendor_names(router: type, method: str) -> None:
    parameters = inspect.signature(getattr(router, method)).parameters
    assert parameters["names"].kind is inspect.Parameter.VAR_KEYWORD


@pytest.mark.parametrize("method", METHODS)
def test_a_misspelled_option_is_still_refused(method: str) -> None:
    subject = {"open_browser": ()}.get(method, ("x",))
    with WebRouter() as router, pytest.raises(TypeError, match="vendr"):
        getattr(router, method)(*subject, vendr="exa")
    with pytest.raises(TypeError, match="vendr"):
        asyncio.run(getattr(AsyncWebRouter(), method)(*subject, vendr="exa"))


def test_a_new_name_fills_in_for_the_old_one() -> None:
    assert vendor_names(None, None, {"vendor": "exa", "vendor_options": {"a": 1}}) == ("exa", {"a": 1})
    assert vendor_names("exa", {"a": 1}, {}) == ("exa", {"a": 1})


@pytest.mark.parametrize("names", [{"vendor": "exa"}, {"vendor_options": {}}])
def test_both_names_of_one_option_are_refused(names: Any) -> None:
    with pytest.raises(TypeError, match="not both"):
        vendor_names("exa", {}, names)


def test_a_response_and_an_error_name_the_vendor() -> None:
    assert SearchResponse(provider="exa", query="q", results=[]).vendor == "exa"
    assert ProviderError("exa", "down").vendor == "exa"


def test_the_vendor_names_are_the_provider_ones() -> None:
    assert web_router.VendorError is web_router.ProviderError
    assert web_router.AllVendorsFailedError is web_router.AllProvidersFailedError
    assert web_router.VendorNotInstalledError is web_router.ProviderNotInstalledError
    assert web_router.NoAnswerVendorError is web_router.NoAnswerProviderError
    assert web_router.VendorName is web_router.Provider
