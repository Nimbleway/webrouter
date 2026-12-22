"""A key's address ranges: checked when minted, stored in normal form, and failing closed when unreadable."""

from __future__ import annotations

import ipaddress
import logging

import pytest
from sqlalchemy import Engine, update

from web_router_gateway.auth import AuthError, Plane, create_virtual_key, records, source
from web_router_gateway.auth.authenticate import Principal
from web_router_gateway.auth.records import key_ranges
from web_router_gateway.auth.source import admit
from web_router_gateway.middleware import ClientAddress, Unresolved
from web_router_gateway.storage.models import virtual_key


def _principal(*ranges: str) -> Principal:
    return Principal(Plane.DATA, "kid", "t", None, None, frozenset(), ranges)


def _at(address: str) -> ClientAddress:
    return ClientAddress(ipaddress.ip_address(address))


def test_ranges_are_stored_in_normal_form_once(engine: Engine) -> None:
    new = create_virtual_key(engine, team="t", allowed_cidrs=("203.0.113.9/24", "203.0.113.0/24", " 2001:db8::1 "))
    with engine.connect() as connection:
        record = records.load(connection, Plane.DATA, new.kid)
    assert record is not None
    assert record.allowed_cidrs == ("203.0.113.0/24", "2001:db8::1/128")


def test_a_key_minted_without_ranges_has_none(engine: Engine) -> None:
    new = create_virtual_key(engine, team="t")
    with engine.connect() as connection:
        record = records.load(connection, Plane.DATA, new.kid)
    assert record is not None and record.allowed_cidrs == ()


@pytest.mark.parametrize(
    ("entry", "message"), [("nope", "not an IP"), ("0.0.0.0/0", "every address"), ("::/0", "every address")]
)
def test_a_bad_or_all_addresses_range_is_refused_at_minting(engine: Engine, entry: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        create_virtual_key(engine, team="t", allowed_cidrs=(entry,))


def test_a_range_that_no_longer_parses_admits_no_one(engine: Engine) -> None:
    new = create_virtual_key(engine, team="t", allowed_cidrs=("203.0.113.0/24",))
    with engine.begin() as connection:
        connection.execute(update(virtual_key).where(virtual_key.c.kid == new.kid).values(allowed_cidrs="corrupted"))
        record = records.load(connection, Plane.DATA, new.kid)
    assert record is not None
    with pytest.raises(AuthError):
        admit(_principal(*record.allowed_cidrs), _at("203.0.113.7"))


def test_a_bad_stored_range_leaves_the_good_ones_working() -> None:
    admit(_principal("corrupted", "203.0.113.0/24"), _at("203.0.113.7"))


def test_an_ipv4_client_never_matches_an_ipv6_range() -> None:
    with pytest.raises(AuthError):
        admit(_principal("::/1"), _at("1.2.3.4"))


@pytest.mark.parametrize(
    ("client", "reason"),
    [
        (None, source.REASON_NO_CLIENT),
        (ClientAddress(None, Unresolved.NO_CLIENT), Unresolved.NO_CLIENT.value),
        (ClientAddress(ipaddress.ip_address("198.51.100.1")), source.REASON_OUTSIDE),
    ],
)
def test_a_refused_client_is_logged_with_its_reason(
    client: ClientAddress | None, reason: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=source.__name__), pytest.raises(AuthError) as refusal:
        admit(_principal("203.0.113.0/24"), client)
    assert refusal.value.status == 403
    assert f"call: {reason} (key id kid)" in caplog.text


def test_a_keys_ranges_are_parsed_once_across_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    parsed: list[str] = []
    monkeypatch.setattr(source, "parse_network", lambda entry: parsed.append(entry) or ipaddress.ip_network(entry))
    for _ in range(3):
        admit(_principal("192.0.2.128/25"), _at("192.0.2.200"))
    assert parsed == ["192.0.2.128/25"]


def test_an_unrestricted_key_needs_no_resolved_client() -> None:
    admit(_principal(), None)


def test_key_ranges_keeps_the_given_order() -> None:
    assert key_ranges(["10.1.0.0/16", "10.0.0.0/16"]) == ("10.1.0.0/16", "10.0.0.0/16")


def test_an_ipv4_mapped_range_is_stored_as_ipv4_and_matches() -> None:
    assert key_ranges(["::ffff:203.0.113.0/120"]) == ("203.0.113.0/24",)
    admit(_principal("::ffff:203.0.113.0/120"), _at("203.0.113.7"))


def test_a_mapped_range_covering_every_ipv4_address_is_refused() -> None:
    with pytest.raises(ValueError, match="every address"):
        key_ranges(["::ffff:0:0/96"])
