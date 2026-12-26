"""The worker's WebSocket for a live view, open while a person has the page."""

from __future__ import annotations

import contextlib
import logging
from typing import TYPE_CHECKING

from pydantic import ValidationError
from starlette.routing import WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from web_router_gateway.browser_worker.constants import LOG_BAD_INPUT, LOG_VIEW_FAILED, WORKER_PROG
from web_router_gateway.browser_worker.control import PersonNotInControl
from web_router_gateway.browser_worker.session import NoSuchSession, OnlySession
from web_router_gateway.browser_worker.view import show

if TYPE_CHECKING:
    from playwright.async_api import Page

_LOG = logging.getLogger(WORKER_PROG)


def view_route(session: OnlySession) -> WebSocketRoute:
    async def view(socket: WebSocket) -> None:
        try:
            control = await session.control(socket.path_params["session_id"])

            async def shown(page: Page) -> None:
                await socket.accept()
                await show(page, socket, control.typed)

            await control.view(shown)
        except (NoSuchSession, PersonNotInControl):
            pass  # a close before the accept refuses the connection
        except WebSocketDisconnect:
            return
        except ValidationError:
            _LOG.warning(LOG_BAD_INPUT)
        except Exception as exc:
            _LOG.warning(LOG_VIEW_FAILED, type(exc).__name__)
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):  # the person left at the same moment
            await socket.close()

    return WebSocketRoute("/session/{session_id}/view", view)
