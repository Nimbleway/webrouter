"""``url_targets``: a direct request's URL, checked for a vendor to fetch or for this machine to fetch."""

from __future__ import annotations

import socket
from typing import Any

import pytest

from web_router.constants_urls import (
    MSG_URL_LOOPBACK,
    MSG_URL_METADATA,
    MSG_URL_PRIVATE,
    MSG_URL_SCHEME,
    MSG_URL_UNRESOLVED,
)
from web_router.routing.url_policy import public_only
from web_router.routing.url_targets import Target, local_target, redirect_target, target_refusal

PUBLIC_IP = "93.184.215.14"
PUBLIC_V6 = "2606:4700::1111"


def fake_dns(monkeypatch: pytest.MonkeyPatch, table: dict[str, list[list[str]]]) -> list[str]:
    """``getaddrinfo`` answering each name from ``table`` in turn, the last one from then on; returns the names asked.

    A name not in the table resolves to :data:`PUBLIC_IP`; one listed with no answers does not resolve.
    """
    asked: list[str] = []

    def getaddrinfo(host: str, port: object, *args: object, **kwargs: object) -> list[tuple[Any, ...]]:
        asked.append(host)
        turns = table.get(host, [[PUBLIC_IP]])
        if not turns:
            raise socket.gaierror("no such name")
        addresses = turns[min(asked.count(host), len(turns)) - 1]
        family = {True: socket.AF_INET6, False: socket.AF_INET}
        return [(family[":" in a], socket.SOCK_STREAM, 6, "", (a, port or 0)) for a in addresses]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return asked


@pytest.mark.parametrize(
    ("addresses", "why"),
    [
        (["127.0.0.1"], MSG_URL_LOOPBACK),
        (["::1"], MSG_URL_LOOPBACK),
        (["169.254.169.254"], MSG_URL_METADATA),  # link-local: the cloud metadata service answers there
        (["fe80::1"], MSG_URL_METADATA),
        (["10.1.2.3"], MSG_URL_PRIVATE),
        (["fc00::1"], MSG_URL_PRIVATE),
        ([PUBLIC_IP, "192.168.1.1"], MSG_URL_PRIVATE),  # any answer refuses, not only the first
    ],
)
def test_a_local_target_whose_name_resolves_to_a_non_public_address_is_refused(
    monkeypatch: pytest.MonkeyPatch, addresses: list[str], why: str
) -> None:
    fake_dns(monkeypatch, {"name.example": [addresses]})

    target = local_target("https://name.example/x")

    assert (target.refused, target.address) == (why, None)
    assert target_refusal("https://name.example/x", "local") == why


@pytest.mark.parametrize(
    ("url", "why"),
    [
        ("http://127.0.0.1:8080/", MSG_URL_LOOPBACK),
        ("http://169.254.169.254/latest/meta-data/", MSG_URL_METADATA),
        ("http://[fe80::1]/", MSG_URL_METADATA),
        ("http://10.0.0.5/", MSG_URL_PRIVATE),
        ("http://localhost/", MSG_URL_LOOPBACK),
        ("file:///etc/passwd", MSG_URL_SCHEME.format(scheme="file")),
    ],
)
def test_a_non_public_url_is_refused_for_either_fetch_without_a_lookup(
    monkeypatch: pytest.MonkeyPatch, url: str, why: str
) -> None:
    asked = fake_dns(monkeypatch, {})

    assert target_refusal(url, "local") == why
    assert target_refusal(url, "hosted") == why
    assert asked == []


def test_a_public_name_is_pinned_to_its_one_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = fake_dns(monkeypatch, {"files.example.com": [[PUBLIC_IP]]})

    target = local_target("https://files.example.com/x.pdf")

    assert target == Target(url="https://files.example.com/x.pdf", host="files.example.com", address=PUBLIC_IP)
    assert asked == ["files.example.com"]


def test_an_ipv4_answer_is_pinned_before_an_ipv6_one(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_dns(monkeypatch, {"dual.example": [[PUBLIC_V6, PUBLIC_IP]]})

    assert local_target("https://dual.example/").address == PUBLIC_IP


def test_an_ipv6_only_name_is_pinned_to_its_ipv6_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_dns(monkeypatch, {"six.example": [[PUBLIC_V6]]})

    assert local_target("https://six.example/").address == PUBLIC_V6


def test_a_public_literal_address_is_judged_as_written_with_no_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = fake_dns(monkeypatch, {})

    target = local_target("http://8.8.8.8/")

    assert (target.refused, target.address, asked) == (None, None, [])


def test_a_name_that_does_not_resolve_is_refused_locally_but_left_to_a_hosted_vendor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_dns(monkeypatch, {"gone.example": []})

    assert target_refusal("https://gone.example/", "local") == MSG_URL_UNRESOLVED
    assert target_refusal("https://gone.example/", "hosted") is None


def test_the_hosted_check_is_the_url_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_dns(monkeypatch, {"rebind.example": [["127.0.0.1"]]})

    assert target_refusal("https://rebind.example/", "hosted") == public_only("https://rebind.example/")
    assert target_refusal("https://rebind.example/", "hosted") == MSG_URL_LOOPBACK


def test_an_unknown_kind_is_refused() -> None:
    with pytest.raises(ValueError, match="'hosted' or 'local'"):
        target_refusal("https://example.com/", "remote")  # type: ignore[arg-type]


def test_a_unicode_name_is_looked_up_as_httpx_connects_to_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """``faß`` is ``fass`` to IDNA 2003 but ``xn--fa-hia`` to httpx; the name httpx connects to is the one checked."""
    asked = fake_dns(monkeypatch, {"xn--fa-hia.example": [["127.0.0.1"]]})

    assert local_target("http://faß.example/").refused == MSG_URL_LOOPBACK
    assert asked == ["xn--fa-hia.example"]


def test_a_redirect_is_joined_to_the_hop_as_asked_and_checked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = fake_dns(monkeypatch, {"intranet.example": [["10.0.0.5"]]})

    relative = redirect_target("https://files.example.com/a/x.pdf", "../b/y.pdf?sig=1")
    private = redirect_target("https://files.example.com/x.pdf", "http://intranet.example/x.pdf")
    loopback = redirect_target("https://files.example.com/x.pdf", "http://127.0.0.1:9000/")

    assert (relative.url, relative.address) == ("https://files.example.com/b/y.pdf?sig=1", PUBLIC_IP)
    assert (private.refused, loopback.refused) == (MSG_URL_PRIVATE, MSG_URL_LOOPBACK)
    assert asked == ["files.example.com", "intranet.example"]


def test_a_target_repr_leaves_out_the_url_a_signed_link_could_carry(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_dns(monkeypatch, {})

    assert "sig=" not in repr(local_target("https://files.example.com/x.pdf?sig=s3cr3t"))
