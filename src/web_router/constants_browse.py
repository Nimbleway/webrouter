"""The built-in browser-session and browse backends: each one's module, class, and the extra that installs it.

Kept apart from :mod:`web_router.registry`, which may not grow, as the live data table is.
"""

from __future__ import annotations

from web_router.types import Provider

BUILTIN_BROWSE_PROVIDERS: dict[str, tuple[str, str, str]] = {
    Provider.ANCHOR.value: ("web_router.providers.anchor_browse", "AnchorBrowseProvider", "all"),
    Provider.BROWSER_USE.value: ("web_router.providers.browser_use", "BrowserUseBrowseProvider", "all"),
    Provider.BROWSERBASE.value: ("web_router.providers.browserbase", "BrowserbaseBrowseProvider", "all"),
    Provider.SKYVERN.value: ("web_router.providers.skyvern", "SkyvernBrowseProvider", "all"),
    Provider.AUTO.value: ("web_router.providers.auto", "AutoBrowseProvider", "all"),
}
"""Task backends are plain httpx, which the ``all`` extra installs, as for the browser table; ``auto`` too."""

BUILTIN_BROWSER_PROVIDERS: dict[str, tuple[str, str, str]] = {
    Provider.STEEL.value: ("web_router.providers.steel", "SteelBrowserProvider", "all"),
    Provider.BROWSERBASE.value: ("web_router.providers.browserbase", "BrowserbaseBrowserProvider", "all"),
    Provider.HYPERBROWSER.value: ("web_router.providers.hyperbrowser", "HyperbrowserBrowserProvider", "all"),
    Provider.ANCHOR.value: ("web_router.providers.anchor", "AnchorBrowserProvider", "all"),
    Provider.KERNEL.value: ("web_router.providers.kernel", "KernelBrowserProvider", "all"),
    Provider.LOCAL.value: ("web_router.providers.local", "LocalBrowserProvider", "all"),
    Provider.LIGHTPANDA.value: ("web_router.providers.lightpanda", "LightpandaBrowserProvider", "all"),
    Provider.AUTO.value: ("web_router.providers.auto_browser", "AutoBrowserProvider", "all"),
}
"""Opening a session needs only httpx, which ``all`` installs, so the vendors name ``all`` rather than ``browser``,
which is Playwright for the handle's page actions and not needed to open one. ``local`` and ``lightpanda`` need only
the standard library, so their column is never quoted."""

BROWSER_OWN_PAGE_PROVIDERS: frozenset[str] = frozenset({Provider.LIGHTPANDA.value})
"""Backends whose browser starts with a page that cannot be driven, so a handle opens a page of its own instead.

Lightpanda lists a placeholder page that answers no navigation and never returns from an evaluation. Every other
backend's first page is its default one, carrying its profile, and a handle reuses it."""
