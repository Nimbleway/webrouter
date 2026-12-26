"""The page a person opens a live view on, and the files it loads."""

from __future__ import annotations

from importlib.resources import files

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from web_router_gateway.api.constants_browser import VIEWER_FILES

HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}
"""No other site may show this page inside its own, where it could steer the person's clicks."""


def viewer_routes() -> list[Route]:
    """The page at the live view's own address, and beside it what it loads. They hold nothing of any session."""
    folder = files("web_router_gateway.api") / "viewer"
    return [_served(path, (folder / name).read_bytes(), kind) for path, (name, kind) in VIEWER_FILES.items()]


def _served(path: str, content: bytes, kind: str) -> Route:
    async def serve(_: Request) -> Response:
        return Response(content, media_type=kind, headers=HEADERS)

    return Route(path, serve)
