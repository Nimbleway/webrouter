"""Where a model's browser may go: http(s) pages, and not the places a page should never reach.

A model driving a browser takes instructions from the pages it reads, so the
browser tools cannot trust the URL a model asks for any more than the links a
page offers. :class:`NavigationPolicy` decides; :class:`NavigationGuard` enforces it on
a live session:

- before ``browser_goto`` touches the page, on the URL it was given;
- on the first request of every chain the context makes, through a
  ``route()``, which aborts a link, a form or a script's request to a refused
  address -- the host's DNS answer included, resolved just before the request
  is let through. Playwright does not route a redirect's later hops;
- while an action runs, on every navigation request -- redirect hops included
  -- and every committed frame navigation, recorded as they happen, so a frame
  that reaches a refused address and is removed before the action ends is
  still caught;
- after every action (and, with ``sites``, before it), on where the page and
  each attached frame ended up -- and, since the route resolves only a chain's
  first hop, on the DNS answers of every name the recorded navigations touched,
  so a redirect hop or a frame sent to an alias of a refused address is caught
  before the result is handed back.

Any of them sends the page back to ``about:blank`` and refuses the action, so
what it loaded is never handed to the model. CDP ``Network.setBlockedURLs``
would block the debugging port inside the browser as well, but over
``connect_over_cdp`` it did not stop a redirect hop to it, so it is not used.

The DNS check narrows DNS rebinding but cannot close it: the browser does its
own lookup after the route lets a request through, and a name with a short TTL
can answer that one differently. ``docs/mcp-server.mdx`` says what is left.
"""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self
from urllib.parse import urlsplit

from web_router._hosts import host_address, is_metadata
from web_router.constants import (
    ENV_MCP_BROWSER_ALLOW_FILE_URLS,
    MCP_BROWSER_ALLOWED_SCHEMES,
    MCP_BROWSER_ALLOWED_URLS,
    MCP_BROWSER_DEFAULT_PORTS,
    MCP_BROWSER_ERROR_PAGE_SCHEMES,
    MCP_BROWSER_FILE_SCHEME,
    MCP_BROWSER_ROUTE_ABORT,
    MCP_BROWSER_ROUTE_PATTERN,
    MCP_BROWSER_SETTLE_RESOLVE_LIMIT,
    MCP_BROWSER_WEBSOCKET_SCHEMES,
    MCP_MSG_BROWSER_REFUSED_CDP,
    MCP_MSG_BROWSER_REFUSED_FILE,
    MCP_MSG_BROWSER_REFUSED_METADATA,
    MCP_MSG_BROWSER_REFUSED_REDIRECT,
    MCP_MSG_BROWSER_REFUSED_SCHEME,
    MCP_MSG_BROWSER_REFUSED_UNPARSEABLE,
    MCP_MSG_BROWSER_REFUSED_UNVERIFIED,
)
from web_router.constants_captcha import EXTENSION_FILE_PREFIX
from web_router.constants_urls import MSG_URL_AMBIGUOUS, MSG_URL_NO_HOST
from web_router.mcp.navigation_dns import ResolutionCache
from web_router.mcp.navigation_rules import (
    close,
    files_allowed,
    is_subframe,
    leave,
    private_allowed,
    private_refusal,
    same_host,
    site_refusal,
)
from web_router.routing.url_policy import _ambiguous

if TYPE_CHECKING:
    from playwright.async_api import Frame, Page, Request, Route, WebSocketRoute


@dataclass(frozen=True)
class NavigationPolicy:
    """The rules for one session: its own debugging endpoint is off limits, and so is everything else listed."""

    cdp_host: str | None = None
    cdp_port: int | None = None
    allow_files: bool = False
    allow_private: bool = True
    sites: tuple[str, ...] = ()
    """The only hosts a page may be on, in lowercase ASCII, each with its subdomains; empty for any host."""

    @classmethod
    def for_session(cls, cdp_url: str, *, allow_files: bool | None = None, allow_private: bool | None = None) -> Self:
        """The policy for a session whose CDP endpoint is ``cdp_url``; each rule per the environment unless given."""
        files = files_allowed() if allow_files is None else allow_files
        return cls(*_host_port(cdp_url), files, private_allowed() if allow_private is None else allow_private)

    def refusal(
        self, url: str, *, websocket: bool = False, current: bool = False, frame: bool = False, part: bool = False
    ) -> str | None:
        """Why ``url`` may not be opened, or ``None`` if it may.

        ``websocket`` admits ``ws:`` / ``wss:``, for a socket the page opens;
        ``current`` admits Chrome's own error page, which is where a refused or
        failed navigation leaves the tab and holds nothing from the address.
        ``frame`` is for a page's subframe: only its network address and
        ``file:`` are judged, since an ``about:srcdoc`` or ``data:`` frame holds
        nothing but what the page itself wrote. ``part`` is for any request that
        opens no page. :attr:`sites` binds a page alone: what it loads may be anywhere.
        """
        if url in MCP_BROWSER_ALLOWED_URLS:
            return None
        try:
            parts = urlsplit(url)
            scheme = parts.scheme.lower()
            host = (parts.hostname or "").rstrip(".").lower()
            port = parts.port or MCP_BROWSER_DEFAULT_PORTS.get(scheme)
        except ValueError:
            return MCP_MSG_BROWSER_REFUSED_UNPARSEABLE
        if scheme == MCP_BROWSER_FILE_SCHEME:
            return (
                None
                if self.allow_files
                else MCP_MSG_BROWSER_REFUSED_FILE.format(env_var=ENV_MCP_BROWSER_ALLOW_FILE_URLS)
            )
        if (current and scheme in MCP_BROWSER_ERROR_PAGE_SCHEMES) or (
            frame and scheme not in MCP_BROWSER_ALLOWED_SCHEMES
        ):
            return None
        allowed = MCP_BROWSER_ALLOWED_SCHEMES | (MCP_BROWSER_WEBSOCKET_SCHEMES if websocket else frozenset())
        if scheme not in allowed:
            return MCP_MSG_BROWSER_REFUSED_SCHEME.format(scheme=scheme or "scheme-less")
        if _ambiguous(url):
            # A browser may read this authority's host differently (url_policy refuses it too).
            return MSG_URL_AMBIGUOUS
        if self.sites and not (websocket or frame or part) and (reason := site_refusal(host, self.sites)):
            return reason
        return self._host_refusal(host, port)

    def resolved_refusal(self, url: str, addresses: Iterable[str]) -> str | None:
        """Why ``url`` may not be opened now that its host has resolved to ``addresses``, or ``None``.

        For the answer a DNS name gave, which :meth:`refusal` never sees: a
        name of anyone's choosing can point at the metadata service or at the
        debugging port on loopback.
        """
        _, port = _host_port(url)
        for address in addresses:
            reason = self._host_refusal(address.split("%", 1)[0].lower(), port)
            if reason is not None:
                return reason
        return None

    def _host_refusal(self, host: str, port: int | None) -> str | None:
        if not host:
            # http:///169.254.169.254/ has no host to urlsplit, while a browser takes the address as its host.
            return MSG_URL_NO_HOST
        if is_metadata(host):
            return MCP_MSG_BROWSER_REFUSED_METADATA
        if not self.allow_private and (reason := private_refusal(host)):
            return reason
        if self.cdp_port is not None and port == self.cdp_port and same_host(host, self.cdp_host):
            return MCP_MSG_BROWSER_REFUSED_CDP
        return None


class NavigationGuard:
    """Holds one session to its :class:`NavigationPolicy`, once :meth:`install` has run on its connected page."""

    def __init__(self, policy: NavigationPolicy) -> None:
        self.policy = policy
        self._page: Page | None = None
        self._blocked: str | None = None
        self._named: dict[tuple[str, int | None], str] = {}
        self._dns = ResolutionCache()
        self._overflowed = False

    async def install(self, page: Page) -> None:
        """Route every request of the page's context through the policy. The handle's connect hook.

        Also watches every navigation request -- a redirect hop included, which the route never sees -- and every frame
        navigation, so a frame that reaches a refused address and is gone by the time :meth:`settle` looks is caught.
        """
        self._page = page
        page.context.on("request", self._on_request)
        if self.policy.sites:
            page.context.on("page", self._on_tab)
        page.on("framenavigated", self._on_frame_navigated)
        await page.context.route(MCP_BROWSER_ROUTE_PATTERN, self._route)
        await page.context.route_web_socket(MCP_BROWSER_ROUTE_PATTERN, self._route_web_socket)

    async def settle(self, *, before: bool = False) -> str | None:
        """Why the page may not stay where it is, having left it; ``before`` an action, a closed one is let through."""
        blocked, self._blocked = self._blocked, None
        named, self._named = self._named, {}
        overflowed, self._overflowed = self._overflowed, False
        if self._page is None or (before and self._page.is_closed()):
            return None
        current = self._where_refused(self._page)
        if blocked is None and current is None:
            # The route resolved only each chain's first hop; a redirect hop or
            # a frame navigation to an alias of a refused address is caught here
            # or not at all, so nothing the action loaded is handed back first.
            if overflowed:
                # Fail closed: resolving only the first names recorded would
                # let a page bury an alias hop behind a crowd of benign hosts.
                current = MCP_MSG_BROWSER_REFUSED_UNVERIFIED
            else:
                for reason in await asyncio.gather(*(self._resolved_refusal(url) for url in named.values())):
                    if reason is not None:
                        current = reason
                        break
        if blocked is None and current is None:
            blocked, self._blocked = self._blocked, None  # a hop flagged, or a page moved, while names resolved
            current = self._where_refused(self._page)
        if blocked is None and current is None:
            return None
        await leave(self._page, close_others=bool(self.policy.sites))
        return blocked or MCP_MSG_BROWSER_REFUSED_REDIRECT.format(reason=current)

    def _flag(self, reason: str | None) -> None:
        if reason is not None and self._blocked is None:
            self._blocked = reason

    async def _on_tab(self, tab: Page) -> None:
        """Close a tab that opened on a refused page: a slow one is listed only after its action settled."""
        if self.policy.refusal(tab.url, current=True) is not None:
            await close(tab)

    def _on_request(self, request: Request) -> None:
        if request.is_navigation_request():
            self._flag(self.policy.refusal(request.url, frame=is_subframe(request)))
            self._record(request.url)

    def _on_frame_navigated(self, frame: Frame) -> None:
        self._flag(self.policy.refusal(frame.url, current=True, frame=frame.parent_frame is not None))
        self._record(frame.url)

    def _record(self, url: str) -> None:
        host, port = _host_port(url)
        if host is None or host_address(host) is not None:
            # A literal address was already judged as it stands; only a name has an answer to check.
            return
        if (host, port) in self._named:
            return
        if len(self._named) >= MCP_BROWSER_SETTLE_RESOLVE_LIMIT:
            # A name the guard will not resolve is a name it cannot vouch for,
            # so the action is refused when it settles rather than half-checked.
            self._overflowed = True
            return
        self._named[(host, port)] = url

    def _where_refused(self, page: Page) -> str | None:
        reason = self.policy.refusal(page.url, current=True)
        for child in page.frames:
            if reason is not None:
                break
            if child.parent_frame is not None:
                reason = self.policy.refusal(child.url, current=True, frame=True)
        return reason

    async def _route(self, route: Route) -> None:
        request = route.request
        if not request.is_navigation_request() and request.url.startswith(EXTENSION_FILE_PREFIX):
            # A CAPTCHA solver's extension adds its own scripts to the page, and solves nothing without them.
            await route.continue_()
            return
        part = not request.is_navigation_request() or is_subframe(request)
        reason = self.policy.refusal(request.url, part=part) or await self._resolved_refusal(request.url)
        if reason is None:
            await route.continue_()
            return
        if request.is_navigation_request():
            self._flag(reason)
        await route.abort(MCP_BROWSER_ROUTE_ABORT)

    async def _route_web_socket(self, route: WebSocketRoute) -> None:
        if (self.policy.refusal(route.url, websocket=True) or await self._resolved_refusal(route.url)) is None:
            # Not awaited: Playwright's async API makes this one call
            # synchronous -- it sends the connect and returns the server-side
            # route -- so awaiting it raises. The real-browser test holds it.
            route.connect_to_server()
        else:
            await route.close()

    async def _resolved_refusal(self, url: str) -> str | None:
        host, port = _host_port(url)
        if host is None or host_address(host) is not None:
            # No name to look up: a literal address was judged as it stands.
            return None
        return await self._dns.get((host, port), lambda: self._resolve(url, host, port))

    async def _resolve(self, url: str, host: str, port: int | None) -> str | None:
        try:
            # On a worker thread: a lookup can take seconds, and every other
            # request of every session waits on this event loop meanwhile.
            answers = await asyncio.to_thread(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError):
            # A name that does not resolve here reaches nothing through the browser either.
            return None
        return self.policy.resolved_refusal(url, (str(answer[4][0]) for answer in answers))


def _host_port(url: str) -> tuple[str | None, int | None]:
    try:
        parts = urlsplit(url)
        return (parts.hostname or "").rstrip(".").lower() or None, parts.port or MCP_BROWSER_DEFAULT_PORTS.get(
            parts.scheme.lower()
        )
    except ValueError:
        return None, None
