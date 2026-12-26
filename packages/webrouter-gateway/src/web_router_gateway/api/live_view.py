"""The WebSocket a person's live view connects to. It takes no Gateway key: a link's code, or its token, opens it.

The first message holds one of them, ``{"code": ...}`` or ``{"token": ...}``, so neither is ever in an address. The
answer is ``{"token", "seconds_left"}``. Then come the page's pictures, as JPEG images, each change of its address,
size, tabs or dialog as JSON, and the other way what the person does. How it ended is told by the close code.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

from starlette.routing import WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from web_router.exceptions import PageClosedError
from web_router_gateway.api import constants_browser as b
from web_router_gateway.api.registry import ApiError
from web_router_gateway.browser import Browsers, Session
from web_router_gateway.browser.live_view import End, LiveView

CLOSE_CODES = {
    End.HANDED_BACK: b.CLOSE_DONE,
    End.LEFT: b.CLOSE_TOO_SLOW,  # told only to a person who is still there
    End.OVER: b.CLOSE_OVER,
    End.TOO_LATE: b.CLOSE_BAD_LINK,
}


def live_view_route(browsers: Browsers) -> WebSocketRoute:
    unopened: set[WebSocket] = set()

    async def handle(socket: WebSocket) -> None:
        if len(unopened) >= b.MOST_UNOPENED:
            await socket.close()  # which refuses it, before the accept
            return
        # The person left, which Starlette tells in the first two, or their connection takes nothing more.
        with contextlib.suppress(WebSocketDisconnect, RuntimeError, TimeoutError):
            unopened.add(socket)
            try:
                await socket.accept()
                hello = await _first_message(socket)
            finally:
                unopened.remove(socket)
            code = await _serve(browsers, socket, hello)
            async with asyncio.timeout(b.CLOSE_SECONDS):
                await socket.close(code)

    return WebSocketRoute(b.LIVE_VIEW_SOCKET_PATH, handle)


async def _serve(browsers: Browsers, socket: WebSocket, hello: dict[str, Any] | None) -> int:
    """Show the page that ``hello``, the socket's first message, opens, and return the close code."""
    found = _opened(browsers, hello) if hello else None
    if found is None:
        return b.CLOSE_BAD_LINK
    session, view, token = found
    await socket.send_json({b.TOKEN: token, b.SECONDS_LEFT: view.seconds_left()})
    try:
        return CLOSE_CODES[await view.show(socket, token)]
    except ApiError:
        return b.CLOSE_NOT_HANDED_OVER
    except PageClosedError:
        session.end()
        return b.CLOSE_OVER
    except KeyError:  # how Starlette tells that a message was not text
        return b.CLOSE_NOT_TEXT


async def _first_message(socket: WebSocket) -> dict[str, Any] | None:
    try:
        async with asyncio.timeout(b.FIRST_MESSAGE_SECONDS):
            message = await socket.receive_json()
    except (TimeoutError, ValueError, KeyError, RecursionError):  # KeyError: it is not text
        return None
    return message if isinstance(message, dict) else None


def _opened(browsers: Browsers, hello: dict[str, Any]) -> tuple[Session, LiveView, str] | None:
    code, token = hello.get(b.CODE), hello.get(b.TOKEN)
    for session, view in browsers.live_views():
        if isinstance(code, str) and (fresh := view.start(code)):
            return session, view, fresh
        if isinstance(token, str) and view.allows(token):
            return session, view, token
    return None
