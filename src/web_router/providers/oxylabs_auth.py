"""Oxylabs credentials: the Web Scraper API's Basic header, and the one ``base_url`` both APIs cannot share."""

from __future__ import annotations

from base64 import b64encode

from web_router.constants_oxylabs_classic import MSG_OXYLABS_ONE_BASE_URL
from web_router.exceptions import ConfigurationError


def basic_auth(username: str, password: str) -> str:
    """The Web Scraper API's HTTP Basic credentials, not a bearer token: extract's and live data's alike."""
    return "Basic " + b64encode(f"{username}:{password}".encode()).decode()


def refuse_one_base_url(*, realtime: bool, web_api: bool, base_url: str | None) -> None:
    """Refuse a host override beside both APIs' credentials: it cannot tell whose host it is.

    Raises:
        ConfigurationError: when ``realtime`` and ``web_api`` are both set and so is ``base_url``.
    """
    if realtime and web_api and base_url:
        raise ConfigurationError(MSG_OXYLABS_ONE_BASE_URL)
