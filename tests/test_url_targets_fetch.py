"""A local fetch built on ``url_targets`` connects only where it checked: pinned hops, rechecked redirects.

Each test drives a short fetch loop over an ``httpx.MockTransport`` that
records every request it is sent; a refused target must never reach it.
"""

from __future__ import annotations

import httpx
import pytest

from tests.test_url_targets import PUBLIC_IP, fake_dns
from web_router.constants_urls import MSG_URL_LOOPBACK, MSG_URL_METADATA, MSG_URL_PRIVATE
from web_router.routing.url_targets import Target, local_target, redirect_target

URL = "https://files.example.com/x.pdf"
OTHER_IP = "93.184.215.15"


def _fetch(url: str, redirects: dict[str, str], sent: list[httpx.Request]) -> str | None:
    """Fetch ``url`` locally, following ``redirects`` (Host header -> location); returns why it stopped, or ``None``."""

    def serve(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        location = redirects.get(request.headers["host"])
        return httpx.Response(302, headers={"location": location}) if location else httpx.Response(200)

    target = local_target(url)
    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        for _ in range(5):
            if target.refused is not None:
                return target.refused
            address, headers, extensions = target.pinned()
            response = client.get(address, headers=headers, extensions=extensions)
            if not response.is_redirect:
                return None
            target = redirect_target(target.url, response.headers["location"])
    return "too many redirects"


def test_the_request_goes_to_the_checked_address_with_the_name_as_host_and_tls_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_dns(monkeypatch, {"files.example.com": [[PUBLIC_IP]]})

    url, headers, extensions = local_target("https://files.example.com:8443/x.pdf").pinned({"Accept": "*/*"})

    assert str(url) == f"https://{PUBLIC_IP}:8443/x.pdf"
    assert headers == {"Accept": "*/*", "Host": "files.example.com:8443"}
    assert extensions == {"sni_hostname": "files.example.com"}


def test_a_literal_address_is_sent_as_it_is() -> None:
    assert local_target("http://8.8.8.8/x").pinned() == (httpx.URL("http://8.8.8.8/x"), {}, {})


def test_a_refused_target_cannot_be_turned_into_a_request() -> None:
    with pytest.raises(ValueError, match="loopback"):
        Target(url="http://127.0.0.1/", host="127.0.0.1", refused=MSG_URL_LOOPBACK).pinned()


def test_a_name_whose_answer_changes_after_the_check_is_never_looked_up_again(monkeypatch: pytest.MonkeyPatch) -> None:
    # The first answer is public; a second lookup would get loopback. The fetch must connect to the first.
    asked = fake_dns(monkeypatch, {"files.example.com": [[PUBLIC_IP], ["127.0.0.1"]]})
    sent: list[httpx.Request] = []

    assert _fetch(URL, {}, sent) is None
    assert [r.url.host for r in sent] == [PUBLIC_IP]
    assert asked == ["files.example.com"]


@pytest.mark.parametrize(
    ("address", "why"),
    [("127.0.0.1", MSG_URL_LOOPBACK), ("169.254.169.254", MSG_URL_METADATA), ("172.16.0.9", MSG_URL_PRIVATE)],
)
def test_a_redirect_to_a_name_that_resolves_privately_is_never_connected_to(
    monkeypatch: pytest.MonkeyPatch, address: str, why: str
) -> None:
    fake_dns(monkeypatch, {"inside.example": [[address]]})
    sent: list[httpx.Request] = []

    assert _fetch(URL, {"files.example.com": "http://inside.example/x.pdf"}, sent) == why
    assert [r.headers["host"] for r in sent] == ["files.example.com"]


def test_a_redirect_to_a_literal_private_address_is_never_connected_to(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_dns(monkeypatch, {})
    sent: list[httpx.Request] = []

    assert _fetch(URL, {"files.example.com": "http://10.0.0.5/x.pdf"}, sent) == MSG_URL_PRIVATE
    assert len(sent) == 1


def test_a_redirect_back_to_a_name_that_now_answers_privately_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # The same name, looked up again for the redirect, now answers loopback: that hop is checked afresh.
    fake_dns(monkeypatch, {"files.example.com": [[PUBLIC_IP], ["127.0.0.1"]]})
    sent: list[httpx.Request] = []

    assert _fetch(URL, {"files.example.com": "/moved.pdf"}, sent) == MSG_URL_LOOPBACK
    assert [r.url.host for r in sent] == [PUBLIC_IP]


def test_each_public_redirect_hop_is_pinned_to_its_own_fresh_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = fake_dns(monkeypatch, {"files.example.com": [[PUBLIC_IP]], "storage.example.net": [[OTHER_IP]]})
    sent: list[httpx.Request] = []

    assert _fetch(URL, {"files.example.com": "https://storage.example.net/x.pdf?sig=1"}, sent) is None
    assert [str(r.url) for r in sent] == [f"https://{PUBLIC_IP}/x.pdf", f"https://{OTHER_IP}/x.pdf?sig=1"]
    assert [r.extensions["sni_hostname"] for r in sent] == ["files.example.com", "storage.example.net"]
    assert asked == ["files.example.com", "storage.example.net"]


def test_a_local_name_that_resolves_privately_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_dns(monkeypatch, {"files.example.com": [["10.9.8.7"]]})
    sent: list[httpx.Request] = []

    assert _fetch(URL, {}, sent) == MSG_URL_PRIVATE
    assert sent == []
