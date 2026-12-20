"""libpq's sslmode on a PostgreSQL URL becomes pg8000's SSL context, or a refusal that names the mode."""

from __future__ import annotations

import ssl

import pytest
from sqlalchemy.engine import make_url

from web_router_gateway.storage import GatewayStoreError
from web_router_gateway.storage.tls import postgres_connect_args

URL = "postgresql+pg8000://gw:pw@db.example.com/gw"


@pytest.mark.parametrize(
    ("mode", "checks_hostname", "verify"),
    [
        ("require", False, ssl.CERT_NONE),
        ("verify-ca", False, ssl.CERT_REQUIRED),
        ("verify-full", True, ssl.CERT_REQUIRED),
    ],
)
def test_encrypting_modes_become_an_ssl_context(mode: str, checks_hostname: bool, verify: ssl.VerifyMode) -> None:
    url, args = postgres_connect_args(make_url(f"{URL}?sslmode={mode}&application_name=gw"))
    assert dict(url.query) == {"application_name": "gw"}
    context = args["ssl_context"]
    assert (context.check_hostname, context.verify_mode) == (checks_hostname, verify)


@pytest.mark.parametrize("query", ["", "?sslmode=disable"])
def test_no_encryption_passes_nothing(query: str) -> None:
    url, args = postgres_connect_args(make_url(URL + query))
    assert (dict(url.query), args) == ({}, {})


@pytest.mark.parametrize("mode", ["prefer", "allow", "bogus"])
def test_modes_pg8000_cannot_honour_are_refused(mode: str) -> None:
    with pytest.raises(GatewayStoreError, match=f"sslmode='{mode}'"):
        postgres_connect_args(make_url(f"{URL}?sslmode={mode}"))
