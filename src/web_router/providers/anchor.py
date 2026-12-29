"""Anchor Browser provider, over the Sessions API.

Browser only; browse tasks are in :mod:`web_router.providers.anchor_browse`.
Talks to the REST endpoint directly rather than through the ``anchorbrowser``
SDK: web-router opens, asks about and ends a session, which an SDK dependency
would not simplify. Install with the ``all`` extra.
Reads ``ANCHOR_API_KEY`` unless a key is passed explicitly.

``timeout``, ``idle_timeout``, ``headless`` and ``viewport`` were checked live
on 2026-12-11: Anchor reported each back as sent, and the page measured the
viewport. ``stealth``, ``solve_captchas`` and ``proxy_country`` were read from
https://docs.anchorbrowser.io/essentials/stealth and
https://docs.anchorbrowser.io/advanced/proxy on 2026-09-24, and checked live on
2026-12-10. The live integration test in ``tests/providers/test_anchor_browser.py``
opens a session with all three and gets past a Cloudflare challenge page; it
cannot tell whether stealth or the CAPTCHA solver cleared it, and it does not
check the exit country. ``proxy_country`` was confirmed by a separate session
that exited from the requested country on 2026-12-10. Since 2026-12-28 a live
test in ``tests/providers/test_anchor_browser_live.py`` reads all three back
from Anchor as sent and finds a German proxy's session exiting from Germany.
Anchor's docs describe one stealth tier (``extra_stealth``), not two,
so ``stealth="low"`` and ``stealth="high"`` send the same field; nothing in the
docs distinguishes a stronger level. The docs say extra stealth is silently
turned off by Anchor when its proxy is not active, so ``stealth`` in
``{"low", "high"}`` requires ``proxy_country`` here -- without that
co-requirement, a caller asking for stealth would silently get none. Anchor's
proxy guide shows an optional ``type`` field (example: ``"anchor_residential"``)
that is not required, so it is left unmapped. ``profile`` (a profile's name)
and ``persist_profile`` map onto ``browser.profile``, and the session's
``live_view_url`` is its control URL -- checked live on 2026-10-20.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, ClassVar

from pydantic import SecretStr

from web_router.constants import ENV_ANCHOR_API_KEY, PROVIDER_ANCHOR
from web_router.constants_anchor import (
    ANCHOR_API_KEY_HEADER,
    ANCHOR_BASE_URL,
    ANCHOR_CONTROL_URL_FIELD,
    ANCHOR_FIELDS,
    ANCHOR_OPEN_PATH,
    ANCHOR_SECONDS_PER_MINUTE,
    ANCHOR_SESSION_PATH,
    ANCHOR_SESSION_STATES,
    ANCHOR_SOLVER_PARTNER,
    ANCHOR_SOLVER_SERVED_BY,
    ANCHOR_STEALTH,
    MSG_ANCHOR_SOLVER_ALONE,
)
from web_router.constants_anchor_proxy import ANCHOR_PROXY_COUNTRIES
from web_router.exceptions import MissingParameterError
from web_router.providers._http import HttpBrowserProvider, ReleaseMethod
from web_router.providers._utils import build_browser_payload
from web_router.types import (
    BrowserRequest,
    BrowserSession,
    BrowserState,
    StealthLevel,
)


def _serves_solver(request: BrowserRequest) -> bool:
    """Whether ``request`` gives Anchor's solver a proxy or a profile: as an option, or in ``provider_options``."""
    if request.proxy_country is not None or request.profile is not None:
        return True
    return any(_holds(request.provider_options, path) for path in ANCHOR_SOLVER_SERVED_BY)


def _holds(options: Any, path: tuple[str, ...]) -> bool:
    """Whether ``options`` has a true value at ``path``; anything on the way that is not a mapping has none."""
    for key in path:
        if not isinstance(options, Mapping):
            return False
        options = options.get(key)
    return bool(options)


def _minutes(seconds: float) -> int:
    # Rounded up, so a session never ends before the caller asked it to; Anchor
    # takes whole minutes only.
    return math.ceil(seconds / ANCHOR_SECONDS_PER_MINUTE)


class AnchorBrowserProvider(HttpBrowserProvider):
    """Opens cloud browser sessions through the Anchor Browser Sessions API.

    Anchor runs a session headful and records it unless told otherwise. Unset
    means unset, so neither is switched off on the caller's behalf: ``headless``
    changes the first, and ``provider_options`` the second.

    Neither default sets Anchor's place in ``auto``: Steel has both, and
    Browserbase and Hyperbrowser record too. Steel's ``headless`` defaults to
    ``false`` and its ``recording`` to ``true``; Browserbase's ``recordSession``
    and Hyperbrowser's ``enableWebRecording`` default to ``true``. Read on
    2026-12-28 at https://steel.dev/docs/sessions/configuration,
    https://docs.browserbase.com/reference/api/create-a-session and
    https://www.hyperbrowser.ai/docs/sessions/parameters.
    """

    name: ClassVar[str] = PROVIDER_ANCHOR
    supported_parameters: ClassVar[frozenset[str]] = frozenset(
        {
            "timeout",
            "idle_timeout",
            "stealth",
            "solve_captchas",
            "proxy_country",
            "profile",
            "persist_profile",
            "headless",
            "viewport",
        }
    )
    stealth_levels: ClassVar[frozenset[StealthLevel]] = frozenset(ANCHOR_STEALTH)
    proxy_countries: ClassVar[frozenset[str] | None] = ANCHOR_PROXY_COUNTRIES
    co_requirements: ClassVar[Mapping[str, Mapping[Any, frozenset[str]]]] = MappingProxyType(
        {
            "stealth": {"low": frozenset({"proxy_country"}), "high": frozenset({"proxy_country"})},
            **HttpBrowserProvider.co_requirements,
        }
    )
    """Anchor turns extra stealth off on its own unless the proxy is active; asking for it without a
    country would silently get none. Saving a profile needs the profile's name. The CAPTCHA solver needs a
    proxy or a profile, either one, which :meth:`unmet_requirements` checks."""

    base_url: ClassVar[str] = ANCHOR_BASE_URL
    open_path: ClassVar[str] = ANCHOR_OPEN_PATH
    release_path: ClassVar[str] = ANCHOR_SESSION_PATH
    status_path: ClassVar[str] = ANCHOR_SESSION_PATH
    release_method: ClassVar[ReleaseMethod] = "DELETE"
    env_api_key: ClassVar[str] = ENV_ANCHOR_API_KEY
    api_key_header: ClassVar[str] = ANCHOR_API_KEY_HEADER

    @classmethod
    def unmet_requirements(cls, request: BrowserRequest) -> dict[str, frozenset[str]]:
        unmet = super().unmet_requirements(request)
        # Anchor answers 400 for its solver with neither a proxy nor a profile, so the call is stopped before it.
        if request.solve_captchas and not _serves_solver(request):
            unmet["solve_captchas"] = ANCHOR_SOLVER_PARTNER
        return unmet

    def validate(self, request: BrowserRequest) -> None:
        try:
            super().validate(request)
        except MissingParameterError as missing:
            # The shared advice names the proxy alone. A profile serves the solver too, so the error says both.
            if set(self.unmet_requirements(request)) != {"solve_captchas"}:
                raise
            raise MissingParameterError(self.name, missing.parameters, detail=MSG_ANCHOR_SOLVER_ALONE) from None

    def _build_payload(self, request: BrowserRequest) -> dict[str, Any]:
        return build_browser_payload(request, ANCHOR_FIELDS, _minutes)

    def _to_session(self, request: BrowserRequest, payload: dict[str, Any]) -> BrowserSession:
        data = payload["data"]
        # Anchor reports no expiry, so `expires_at` stays unset. Its live view is
        # interactive unless the session was opened read-only, so it is the
        # control URL, never `live_view_url`.
        return BrowserSession(
            provider=self.name,
            session_id=data["id"],
            cdp_url=SecretStr(data["cdp_url"]),
            control_url=self._secret_field(data, ANCHOR_CONTROL_URL_FIELD),
            raw=payload,
        )

    def _fetch(self, session_id: str) -> BrowserState:
        return self._state(self._get(self._session_path(session_id, self.status_path)))

    async def _afetch(self, session_id: str) -> BrowserState:
        return self._state(await self._aget(self._session_path(session_id, self.status_path)))

    def _orphan_id(self, payload: dict[str, Any]) -> str | None:
        # Anchor wraps every answer in `data`, so the id is one level below
        # where the base class looks for it.
        data = payload.get("data")
        return super()._orphan_id(data) if isinstance(data, dict) else None

    def _state(self, payload: dict[str, Any]) -> BrowserState:
        return self.state_of(payload["data"]["status"], ANCHOR_SESSION_STATES)
