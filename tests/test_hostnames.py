"""The shared reading of a hostname: as a browser maps it (UTS #46), and by subtree."""

from __future__ import annotations

import socket
import unicodedata

import pytest

from web_router import _hostnames
from web_router._hostnames import browser_host, canonical_host
from web_router._urls import host_of
from web_router.constants_merge import URL_HIDDEN
from web_router.constants_urls import MSG_URL_AMBIGUOUS, MSG_URL_LOOPBACK, URL_REFUSED_KEY
from web_router.providers._url_match import bare_url
from web_router.routing.url_policy import public_as_written, public_only, screened

_SNOWMAN = "\u2603.net"  # an emoji-style name a browser opens; idna's own encoder refuses it


@pytest.mark.parametrize(
    ("host", "mapped"),
    [
        ("fa\u00df.de", "xn--fa-hia.de"),  # the URL Standard keeps ß; IDNA 2003 would map it to fass.de
        ("Example.COM.", "example.com"),  # case, and one root dot
        ("example.com..", "example.com."),  # only one root dot is dropped
        ("\u00e9.a_b.com", "xn--9ca.a_b.com"),  # an underscore, which a browser opens, is kept
        ("xn--zz.com", "xn--zz.com"),  # an ASCII host is not judged: a bad A-label passes as a browser sends it
    ],
)
def test_a_host_is_read_as_a_browser_maps_it(host: str, mapped: str) -> None:
    assert browser_host(host) == mapped


_JOINER = "a\u200db.com"  # a zero-width joiner between Latin letters, which the URL Standard refuses
_MAPS_TO_PERCENT = ["a\uff05b.example"]  # full-width % maps to %
_MAPS_TO_REFUSED = [f"a{chr(0xFF00 + ord(char) - 0x20)}b.example" for char in "\\^|<>["]  # full-width forms
# A bidi name needs the rule in every label; U+10D40 is a right-to-left letter newer than some Unicode tables.
_BIDI_NAME = [
    "\u00e9.xn--4db.123.example",
    "\U00010d40.123.example",
    "\u0627.123.example",  # an Arabic label beside digits
]
_REFUSED = ["\u00ad", "\u00e9..com", "xn--\u00e9.com", "\u00e9.xn--", "\u00e9.xn--abc-.com", _JOINER, "\u0301a.com"]


@pytest.mark.parametrize("host", [*_REFUSED, *_BIDI_NAME, *_MAPS_TO_PERCENT, *_MAPS_TO_REFUSED])
def test_a_host_a_browser_refuses_reads_as_none(host: str) -> None:
    assert browser_host(host) is None
    assert public_as_written(f"http://{host}/") == MSG_URL_AMBIGUOUS


def test_url_matching_keeps_a_root_dot_and_maps_the_rest() -> None:
    assert bare_url("https://Fa\u00df.DE./a") == "https://xn--fa-hia.de./a"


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
    assert host_of(f"http://{_JOINER}/x") == URL_HIDDEN  # a refused host is never shown


# A policy entry must pass IDNA 2008, which refuses some hosts browsers open: an emoji, such as xn--n3h.net.
@pytest.mark.parametrize("entry", ["xn--n3h.net", "xn--zz.com", *_BIDI_NAME])
def test_an_entry_idna_2008_refuses_is_refused(entry: str) -> None:
    assert canonical_host(entry) is None


_UNKNOWN_BEFORE_JOINER = "\u00e9\u200da.com"


@pytest.fixture
def unknown_e(monkeypatch: pytest.MonkeyPatch) -> None:
    """Look ``é`` up as a character newer than this Python's Unicode tables, which raises in idna."""
    known = unicodedata.name

    def name(char: str, *default: str) -> str:
        if char == "\u00e9":
            raise ValueError("no such name")
        return known(char, *default)

    monkeypatch.setattr(unicodedata, "name", name)  # the module idna looks characters up in


@pytest.mark.usefixtures("unknown_e")
def test_a_host_with_a_joiner_after_an_unknown_character_is_refused() -> None:
    assert browser_host(_UNKNOWN_BEFORE_JOINER) is None
    assert canonical_host(_UNKNOWN_BEFORE_JOINER) is None
    assert browser_host("\x01\u200da.com") is None  # a control character has no name either


@pytest.mark.usefixtures("unknown_e")
def test_a_refused_host_is_dropped_and_the_url_beside_it_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    def public(host: str, port: int | None, *args: object, **kwargs: object) -> list[tuple[object, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", port or 443))]

    monkeypatch.setattr(socket, "getaddrinfo", public)
    kept, refused = screened([f"http://{_UNKNOWN_BEFORE_JOINER}/", "https://example.com/"], public_only)
    assert kept == ["https://example.com/"]
    assert refused == {URL_REFUSED_KEY.format(host=URL_HIDDEN): MSG_URL_AMBIGUOUS}


def _nested(levels: int) -> str:
    """A name whose ``xn--`` label decodes to a name holding another such label, ``levels`` deep."""
    label = "xn--9ca"
    for _ in range(levels):
        label = "xn--" + ("a\u3002" + label).encode("punycode").decode("ascii")
    return f"\u00e9.{label}.example"


def test_an_a_label_is_checked_alone_never_by_reading_the_name_again(monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[str] = []
    read = _hostnames.browser_name

    def counted(host: str) -> str | None:
        reads.append(host)
        return read(host)

    monkeypatch.setattr(_hostnames, "browser_name", counted)
    assert browser_host(_nested(2)) is None
    assert reads == [_nested(2)]  # each nested label would read the name again, as deep as it goes
    assert browser_host(_nested(600)) is None
    assert browser_host("\u00e9.xn--9ca.example") == "xn--9ca.xn--9ca.example"
