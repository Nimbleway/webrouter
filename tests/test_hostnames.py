"""The shared reading of a hostname: as a browser maps it (UTS #46), and by subtree."""

from __future__ import annotations

import socket

import pytest

from web_router._hostnames import browser_host, canonical_host, in_subtree
from web_router._urls import host_of
from web_router.constants_urls import MSG_URL_AMBIGUOUS, MSG_URL_LOOPBACK
from web_router.providers._url_match import bare_url
from web_router.routing.url_policy import public_as_written, public_only

_SNOWMAN = "\u2603.net"  # an emoji-style name a browser opens; idna's own encoder refuses it


@pytest.mark.parametrize(
    ("host", "mapped"),
    [
        ("fa\u00df.de", "xn--fa-hia.de"),  # the URL Standard keeps ß; IDNA 2003 would map it to fass.de
        ("\uff45\uff58\uff41\uff4d\uff50\uff4c\uff45\uff0e\uff43\uff4f\uff4d", "example.com"),  # full-width
        ("Example.COM.", "example.com"),  # case, and one root dot
        ("example.com..", "example.com."),  # only one root dot is dropped
        ("\u0430pple.com", "xn--pple-43d.com"),  # a Cyrillic letter a (U+0430) is not the Latin one
        (_SNOWMAN, "xn--n3h.net"),
        ("\u00e9.a_b.com", "xn--9ca.a_b.com"),  # an underscore, which a browser opens, is kept
        ("\u05d0.example.com", "xn--4db.example.com"),  # a right-to-left label beside left-to-right ones
        ("xn--zz.com", "xn--zz.com"),  # an ASCII host is not judged: a bad A-label passes as a browser sends it
    ],
)
def test_a_host_is_read_as_a_browser_maps_it(host: str, mapped: str) -> None:
    assert browser_host(host) == mapped


_JOINER = "a\u200db.com"  # a zero-width joiner between Latin letters, which the URL Standard refuses
_BIDI = "\u05d0a.com"  # a Hebrew letter then a Latin one in one label, which the bidi rule refuses
_MAPS_TO_PERCENT = ["a\uff05b.example", "\u00e9\uff05b.example"]  # full-width % maps to %, plain or encoded
_MAPS_TO_REFUSED = [f"a{chr(0xFF00 + ord(char) - 0x20)}b.example" for char in "\\^|<>["]  # full-width forms
# A bidi name needs the rule in every label; U+10D40 is a right-to-left letter newer than some Unicode tables.
_BIDI_NAME = [
    "\u05d0.123.example",
    "\u00e9.xn--4db.123.example",
    "\U00010d40.123.example",
]
_REFUSED = ["a\x80b.com", "\u3002", "\u00ad", "\u00e9..com", "xn--\u00e9.com", "\u00e9.xn--", _JOINER, _BIDI]


@pytest.mark.parametrize("host", [*_REFUSED, *_BIDI_NAME, *_MAPS_TO_PERCENT, *_MAPS_TO_REFUSED])
def test_a_host_a_browser_refuses_reads_as_none(host: str) -> None:
    assert browser_host(host) is None
    assert public_as_written(f"http://{host}/") == MSG_URL_AMBIGUOUS


@pytest.mark.parametrize(
    ("host", "domain", "inside"),
    [
        ("example.com", "example.com", True),
        ("docs.example.com", "example.com", True),
        ("badexample.com", "example.com", False),
    ],
)
def test_a_domain_covers_itself_and_its_subdomains_only(host: str, domain: str, inside: bool) -> None:
    assert in_subtree(host, domain) is inside


def test_url_matching_reads_an_emoji_host_and_a_bad_a_label_as_before() -> None:
    assert bare_url(f"https://{_SNOWMAN}/a") == bare_url("https://xn--n3h.net/a") == "https://xn--n3h.net/a"
    assert bare_url("https://XN--ZZ.com/a") == "https://xn--zz.com/a"


def test_public_only_admits_an_emoji_host_as_before() -> None:
    assert public_as_written(f"https://{_SNOWMAN}/") is None


def test_public_only_looks_up_the_name_a_browser_connects_to(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def fake(host: str, port: object, *args: object, **kwargs: object) -> list[tuple[object, ...]]:
        asked.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port or 80))]

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    assert public_only("http://fa\u00df.example/") == MSG_URL_LOOPBACK
    assert asked == ["xn--fa-hia.example"]


def test_a_record_names_the_host_the_policy_judged() -> None:
    assert host_of("http://fa\u00df.localhost/x") == "http://xn--fa-hia.localhost"


@pytest.mark.parametrize(
    "entry",
    [
        _JOINER,
        "xn--ab-m1t.com",
        _BIDI,
        _SNOWMAN,
        "xn--n3h.net",
        "xn--zz.com",
        "*.example.com",
        "a..com",
        "a\x80.com",
        *_BIDI_NAME,
    ],
)
def test_an_entry_no_request_host_could_equal_or_idna_refuses_is_refused(entry: str) -> None:
    assert canonical_host(entry) is None


def test_an_entry_takes_the_mapped_form() -> None:
    assert canonical_host("Fa\u00df.DE.") == canonical_host("xn--fa-hia.de") == "xn--fa-hia.de"
    assert canonical_host("a_b.Example.com") == "a_b.example.com"  # an underscore is in names browsers open
