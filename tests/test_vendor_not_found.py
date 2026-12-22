"""``VendorNotFoundError`` covers every unknown vendor: a backend's name, or one the data API catalog lacks."""

from __future__ import annotations

import pytest

import web_router
from web_router import WebRouter
from web_router.exceptions import NoAnswerProviderError
from web_router.exceptions_vendors import DataApiNotFoundError
from web_router.exceptions_vendors import VendorNotFoundError as CatalogImport


def test_an_unknown_backend_is_caught_by_either_name() -> None:
    for caught in (web_router.VendorNotFoundError, web_router.ProviderNotFoundError):
        with WebRouter() as router, pytest.raises(caught) as raised:
            router.search("q", vendor="nobody")
        assert type(raised.value) is web_router.ProviderNotFoundError
        assert raised.value.name == "nobody"


def test_an_unknown_backend_keeps_its_message_and_attributes() -> None:
    error = web_router.ProviderNotFoundError("nobody", ["exa", "brave", "exa"])

    assert (error.name, error.available) == ("nobody", ["brave", "exa"])
    assert str(error) == "Unknown provider 'nobody'. Available providers: brave, exa." and error.args == (str(error),)


@pytest.mark.parametrize("name", ["nobody", "nobody.metrics.query"])
def test_the_catalogs_own_error_is_a_vendor_error_and_not_a_provider_one(name: str) -> None:
    with WebRouter() as router, pytest.raises(web_router.VendorNotFoundError) as raised:
        router.data_api_endpoint(name) if "." in name else router.data_api(name)

    assert type(raised.value) is web_router.DataApiNotFoundError is DataApiNotFoundError
    assert raised.value.name == name
    assert not isinstance(raised.value, web_router.ProviderNotFoundError)


def test_no_answer_backend_is_an_unknown_vendor_too() -> None:
    assert issubclass(NoAnswerProviderError, web_router.VendorNotFoundError)


def test_the_catalog_modules_import_path_still_names_the_same_class() -> None:
    assert CatalogImport is web_router.VendorNotFoundError
    assert CatalogImport("x", "message").name == "x" and str(CatalogImport("x", "message")) == "message"
