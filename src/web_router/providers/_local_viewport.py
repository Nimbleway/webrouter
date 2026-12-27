"""Sizing a local browser's page to the viewport a caller asked for."""

from __future__ import annotations

from web_router.constants import MSG_LOCAL_VIEWPORT_FAILED, PROVIDER_LOCAL
from web_router.constants_local import MSG_LOCAL_PROFILE_VIEWPORT
from web_router.exceptions import ProviderError
from web_router.providers._local_cdp import CdpConnection, CdpError
from web_router.types import Viewport


def size_page(port: int, path: str, viewport: Viewport, executable: str, *, private: bool) -> None:
    """Resize the browser's window around a page of exactly ``viewport``, over its CDP endpoint."""
    try:
        with CdpConnection(port, path) as cdp:
            page = cdp.first_page()
            window = cdp.call("Browser.getWindowForTarget", {"targetId": page})["windowId"]
            cdp.call(
                "Browser.setContentsSize", {"windowId": window, "width": viewport.width, "height": viewport.height}
            )
    except (OSError, ValueError, KeyError, CdpError) as exc:
        if private:
            raise ProviderError(PROVIDER_LOCAL, MSG_LOCAL_PROFILE_VIEWPORT) from None
        detail = MSG_LOCAL_VIEWPORT_FAILED.format(
            path=executable, width=viewport.width, height=viewport.height, detail=exc
        )
        raise ProviderError(PROVIDER_LOCAL, detail, original=exc) from exc
